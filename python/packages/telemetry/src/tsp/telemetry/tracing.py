from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from typing import Any, Literal

from .config import TelemetryConfig
from .errors import add_error_reporter, sentry_reporter

log = logging.getLogger("tsp.telemetry")

try:  # the ``otel`` extra; without it tracing is a no-op
    from opentelemetry import propagate, trace
    from opentelemetry.trace import Link, SpanKind, Status, StatusCode

    _HAVE_API = True
except ImportError:  # pragma: no cover - exercised by the image check, not the test run
    _HAVE_API = False

Kind = Literal["internal", "server", "client", "consumer", "producer"]

# Process-wide: one tracer provider however many apps or workers call setup().
_lock = threading.Lock()
_provider: Any = None
_owners = 0


def tracing_available() -> bool:
    """True when the OpenTelemetry API is installed (the ``otel`` extra)."""
    return _HAVE_API


def _tracer(name: str) -> Any:
    if _provider is not None:
        return _provider.get_tracer(name)
    # No provider of ours: use the global one, a no-op unless the product set up OpenTelemetry itself.
    return trace.get_tracer(name)


class Span:
    """A thin wrapper so callers do not depend on OpenTelemetry being installed."""

    def __init__(self, inner: Any = None):
        self._inner = inner

    @property
    def recording(self) -> bool:
        return self._inner is not None and self._inner.is_recording()

    @property
    def trace_id(self) -> str | None:
        if not self.recording:
            return None
        ctx = self._inner.get_span_context()
        return f"{ctx.trace_id:032x}" if ctx.is_valid else None

    def set_attribute(self, key: str, value: str | int | float | bool) -> None:
        if self.recording:
            self._inner.set_attribute(key, value)

    def set_name(self, name: str) -> None:
        if self.recording:
            self._inner.update_name(name)

    def set_error(self, description: str | None = None) -> None:
        if self.recording:
            self._inner.set_status(Status(StatusCode.ERROR, description))

    def record_error(self, exc: BaseException) -> None:
        if self.recording:
            self._inner.record_exception(exc)
            self._inner.set_status(Status(StatusCode.ERROR, f"{type(exc).__name__}: {exc}"))


_NOOP = Span()


@contextmanager
def span(
    name: str,
    *,
    kind: Kind = "internal",
    attributes: Mapping[str, str | int | float | bool] | None = None,
    parent: Mapping[str, str] | None = None,
    link: Mapping[str, str] | None = None,
    tracer: str = "tsp",
) -> Iterator[Span]:
    """Run the block inside a span. An exception is recorded on the span and re-raised.

    ``parent`` takes W3C trace headers (``traceparent``) from an incoming request, so the span
    joins the caller's trace. ``link`` takes headers saved earlier (for example when a job was
    enqueued); the span starts a new trace that points back at that one.
    """
    if not _HAVE_API:
        yield _NOOP
        return
    context = propagate.extract(dict(parent)) if parent else None
    links = []
    if link:
        linked = trace.get_current_span(propagate.extract(dict(link))).get_span_context()
        if linked.is_valid:
            links.append(Link(linked))
    with _tracer(tracer).start_as_current_span(
        name,
        context=context,
        kind=getattr(SpanKind, kind.upper()),
        attributes=dict(attributes or {}),
        links=links,
        record_exception=False,
        set_status_on_exception=False,
    ) as inner:
        wrapped = Span(inner)
        try:
            yield wrapped
        except BaseException as exc:
            wrapped.record_error(exc)
            raise


def current_trace_id() -> str | None:
    """Hex trace id of the active sampled trace, or None when nothing is being recorded.

    Reads the span context rather than the span, so it still works inside a non-recording child
    (for example one started by a library through a different, no-op tracer)."""
    if not _HAVE_API:
        return None
    ctx = trace.get_current_span().get_span_context()
    return f"{ctx.trace_id:032x}" if ctx.is_valid and ctx.trace_flags.sampled else None


def inject() -> dict[str, str]:
    """W3C trace headers for the active trace (``{}`` when there is none), to store with work
    that runs later or to send to another service."""
    if not _HAVE_API or not trace.get_current_span().get_span_context().is_valid:
        return {}
    carrier: dict[str, str] = {}
    propagate.inject(carrier)
    return carrier


class Telemetry:
    """What ``setup()`` started. Call ``shutdown()`` on exit so buffered spans and errors are sent."""

    def __init__(self, owns_provider: bool, cleanups: list[Callable[[], None]]):
        self._owns = owns_provider
        self._cleanups = cleanups
        self._closed = False

    @property
    def tracing(self) -> bool:
        return self._owns

    def shutdown(self) -> None:
        global _provider, _owners
        if self._closed:
            return
        self._closed = True
        for cleanup in reversed(self._cleanups):
            try:
                cleanup()
            except Exception:
                log.warning("telemetry cleanup failed", exc_info=True)
        if not self._owns:
            return
        with _lock:
            _owners -= 1
            if _owners == 0 and _provider is not None:
                provider, _provider = _provider, None
                provider.shutdown()


def setup(
    config: TelemetryConfig,
    *,
    service_name: str = "tsp",
    exporter: Any = None,
) -> Telemetry:
    """Start what ``config`` turns on. With everything off this does nothing.

    Safe to call more than once in a process (several apps in tests, the API plus an in-process
    worker): the first call creates the tracer provider, later calls share it, and it is shut
    down when the last owner calls ``shutdown()``. ``exporter`` replaces the configured exporter
    (tests pass an in-memory one).
    """
    global _provider, _owners
    cleanups: list[Callable[[], None]] = []
    if config.error_tracker == "sentry":
        assert config.error_tracker_dsn  # checked by TelemetryConfig
        report, flush = sentry_reporter(config.error_tracker_dsn, config.environment)
        cleanups.append(add_error_reporter(report))
        cleanups.append(flush)
    if config.tracing == "off" and exporter is None:
        return Telemetry(False, cleanups)
    try:
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import (
            BatchSpanProcessor,
            ConsoleSpanExporter,
            SimpleSpanProcessor,
        )
        from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
    except ImportError:
        raise RuntimeError(
            f"TSP_TRACING={config.tracing} needs the otel extra: install tsp-telemetry[otel]"
        ) from None
    with _lock:
        if _provider is None:
            attrs: dict[str, str] = {"service.name": config.service_name or service_name}
            if config.environment:
                attrs["deployment.environment.name"] = config.environment
            provider = TracerProvider(
                resource=Resource.create(attrs),
                sampler=ParentBased(TraceIdRatioBased(config.sample_ratio)),
            )
            if exporter is not None:
                provider.add_span_processor(SimpleSpanProcessor(exporter))
            elif config.tracing == "console":
                provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
            else:
                from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

                provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
            _provider = provider
            log.info(
                "tracing on",
                extra={"fields": {"exporter": config.tracing, "service": attrs["service.name"]}},
            )
        _owners += 1
    if config.auto_spans:
        from .auto import install

        cleanups.append(install())
    return Telemetry(True, cleanups)
