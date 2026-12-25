# tsp-telemetry

Optional OpenTelemetry tracing and an error-tracker hook for the API (`tsp.server`) and the job workers (`tsp.jobs`), imported as `tsp.telemetry`. Off by default: nothing is exported until `TSP_TRACING` is set, and with no extras installed every helper is a no-op. See [docs/aws/08-observability.md](../../../docs/aws/08-observability.md).

With tracing on, `setup()` also traces every SQL statement (SQLAlchemy engine events) and every outgoing `httpx` request (`tsp.telemetry.auto`), without their parameters or query strings. When the path of a URL is itself the secret (a webhook address), send the request with `extensions={"tsp_hide_url_path": True}` and only the scheme and host are recorded. `TSP_TRACE_AUTO=0` turns that off.
