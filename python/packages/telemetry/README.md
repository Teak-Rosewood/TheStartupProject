# tsp-telemetry

Optional OpenTelemetry tracing and an error-tracker hook for the API (`tsp.server`) and the job workers (`tsp.jobs`), imported as `tsp.telemetry`. Off by default: nothing is exported until `TSP_TRACING` is set, and with no extras installed every helper is a no-op. See [docs/aws/08-observability.md](../../../docs/aws/08-observability.md).
