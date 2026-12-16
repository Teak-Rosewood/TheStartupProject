from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

Tracing = Literal["off", "otlp", "console"]
ErrorTracker = Literal["off", "sentry"]

_TRACING: tuple[Tracing, ...] = ("off", "otlp", "console")
_TRACKERS: tuple[ErrorTracker, ...] = ("off", "sentry")
_NO = {"0", "false", "no", "off"}


@dataclass(frozen=True)
class TelemetryConfig:
    """What to turn on. Every field defaults to off.

    The OTLP exporter reads its own standard variables (``OTEL_EXPORTER_OTLP_ENDPOINT``,
    ``OTEL_EXPORTER_OTLP_HEADERS``), so they are not repeated here.
    """

    tracing: Tracing = "off"
    # OTEL_SERVICE_NAME; when unset, setup() uses the default its caller passes ("tsp-api", ...).
    service_name: str | None = None
    # Fraction of new traces kept (0 to 1). A request that arrives with a sampled parent is kept.
    sample_ratio: float = 1.0
    error_tracker: ErrorTracker = "off"
    error_tracker_dsn: str | None = field(default=None, repr=False)
    environment: str | None = None
    # With tracing on, also trace every SQL statement and outgoing httpx request (TSP_TRACE_AUTO).
    auto_spans: bool = True

    def __post_init__(self) -> None:
        if self.tracing not in _TRACING:
            raise ValueError(f"TSP_TRACING must be one of {', '.join(_TRACING)}")
        if self.error_tracker not in _TRACKERS:
            raise ValueError(f"TSP_ERROR_TRACKER must be one of {', '.join(_TRACKERS)}")
        if not 0.0 <= self.sample_ratio <= 1.0:
            raise ValueError("TSP_TRACE_SAMPLE_RATIO must be between 0 and 1")
        if self.error_tracker == "sentry" and not self.error_tracker_dsn:
            raise ValueError("TSP_ERROR_TRACKER=sentry needs SENTRY_DSN")

    @property
    def enabled(self) -> bool:
        return self.tracing != "off" or self.error_tracker != "off"

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> TelemetryConfig:
        e = os.environ if environ is None else environ
        ratio = e.get("TSP_TRACE_SAMPLE_RATIO", "").strip()
        try:
            sample_ratio = float(ratio) if ratio else 1.0
        except ValueError:
            raise ValueError("TSP_TRACE_SAMPLE_RATIO must be a number between 0 and 1") from None
        return cls(
            tracing=(e.get("TSP_TRACING") or "off").strip().lower(),  # type: ignore[arg-type]
            service_name=e.get("OTEL_SERVICE_NAME") or None,
            sample_ratio=sample_ratio,
            error_tracker=(e.get("TSP_ERROR_TRACKER") or "off").strip().lower(),  # type: ignore[arg-type]
            error_tracker_dsn=e.get("SENTRY_DSN") or None,
            environment=e.get("TSP_ENV") or None,
            auto_spans=(e.get("TSP_TRACE_AUTO") or "1").strip().lower() not in _NO,
        )
