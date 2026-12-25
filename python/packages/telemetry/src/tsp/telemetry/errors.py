from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping
from typing import Any

log = logging.getLogger("tsp.telemetry")

ErrorReporter = Callable[[BaseException, Mapping[str, Any]], None]
"""Called with the exception and a small context dict (request id, path, job name, trace id).
The context never holds request bodies or job payloads."""

_reporters: list[ErrorReporter] = []


def add_error_reporter(reporter: ErrorReporter) -> Callable[[], None]:
    """Register ``reporter``; returns a function that removes it again."""
    _reporters.append(reporter)

    def remove() -> None:
        if reporter in _reporters:
            _reporters.remove(reporter)

    return remove


def clear_error_reporters() -> None:
    _reporters.clear()


def report_error(exc: BaseException, **context: Any) -> None:
    """Hand ``exc`` to every registered reporter. A failing reporter is logged, never raised:
    error reporting must not turn one failure into two."""
    if not _reporters:
        return
    from .tracing import current_trace_id

    trace_id = current_trace_id()
    if trace_id and "trace_id" not in context:
        context["trace_id"] = trace_id
    for reporter in list(_reporters):
        try:
            reporter(exc, context)
        except Exception:
            log.warning("error reporter %r failed", reporter, exc_info=True)


def _privacy_options(sdk_version: str) -> dict[str, Any]:
    """SDK options that keep local variables and personal data out of events. Sentry 3 moved them
    under ``data_collection`` (where user data is on by default); Sentry 2 has flat options."""
    if int(sdk_version.split(".")[0]) >= 3:
        return {
            "data_collection": {
                "stack_frame_variables": False,
                "user_info": False,
                "http_bodies": [],
            }
        }
    return {"include_local_variables": False, "send_default_pii": False}


# PostgreSQL names the offending values here, such as "Key (email)=(a@b.c) already exists."
_ROW_VALUES = re.compile(r"^(DETAIL:).*$", re.MULTILINE)


def _hide_row_values(event: Any, hint: Any) -> Any:
    for value in (event.get("exception") or {}).get("values") or []:
        if value.get("value"):
            value["value"] = _ROW_VALUES.sub(r"\1 [hidden]", value["value"])
    return event


def sentry_reporter(
    dsn: str, environment: str | None = None
) -> tuple[ErrorReporter, Callable[[], None]]:
    """A reporter that sends to Sentry (or anything that speaks its protocol), and a flush function.

    Sentry's automatic integrations stay off, so only errors handed to ``report_error`` are sent
    (no duplicate events from its own FastAPI or logging hooks) and no request data is attached;
    the event carries the exception, its stack and the context passed to ``report_error``. The
    stack frames carry no local variables (the SDK attaches them by default, and they can hold
    tokens, keys or request bodies), personal data stays off and the ``DETAIL:`` line of a database
    error, which quotes row values, is blanked.
    """
    try:
        import sentry_sdk
    except ImportError:
        raise RuntimeError(
            "TSP_ERROR_TRACKER=sentry needs the sentry extra: install tsp-telemetry[sentry]"
        ) from None
    sentry_sdk.init(
        dsn=dsn,
        environment=environment,
        default_integrations=False,
        auto_enabling_integrations=False,
        before_send=_hide_row_values,
        **_privacy_options(str(getattr(sentry_sdk, "VERSION", "2"))),
    )

    def report(exc: BaseException, context: Mapping[str, Any]) -> None:
        with sentry_sdk.new_scope() as scope:
            for key, value in context.items():
                scope.set_tag(key, str(value))
            sentry_sdk.capture_exception(exc)

    def flush() -> None:
        sentry_sdk.flush(timeout=2)

    return report, flush
