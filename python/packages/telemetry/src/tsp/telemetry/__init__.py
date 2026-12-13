"""Optional tracing and error reporting for the API and the job workers. Off by default.

Tracing uses OpenTelemetry when the ``otel`` extra is installed; without it every helper here is
a no-op, so the runtime modules can call them unconditionally. Nothing is exported until
``setup()`` is called with tracing turned on (``TSP_TRACING=otlp`` or ``console``).

Error reporting is a hook: ``add_error_reporter(fn)`` registers a callable that the API's
unhandled-error handler and the job worker call with the exception and a small context dict.
``setup()`` registers a Sentry reporter when ``TSP_ERROR_TRACKER=sentry`` (``sentry`` extra).
"""

from .config import TelemetryConfig
from .errors import ErrorReporter, add_error_reporter, clear_error_reporters, report_error
from .tracing import (
    Span,
    Telemetry,
    current_trace_id,
    inject,
    setup,
    span,
    tracing_available,
)

__all__ = [
    "ErrorReporter",
    "Span",
    "Telemetry",
    "TelemetryConfig",
    "add_error_reporter",
    "clear_error_reporters",
    "current_trace_id",
    "inject",
    "report_error",
    "setup",
    "span",
    "tracing_available",
]
