# 08 · Observability and cost control

## Logs
Containers log to CloudWatch Logs with **14-day retention** by default (log storage is a surprise cost; raise it per log group only if needed). `tsp.server` writes one JSON object per line with a request ID, so Logs Insights queries work.

**Retention for Indian production use.** Indian CERT-In directions expect security-relevant ICT logs to be kept for a rolling 180 days, inside India **(verify applicability to your business)**. 14 days is the cost-saving default for development; before production, raise the retention of the API, database and host log groups (or export them to an S3 bucket in `ap-south-1`, which is cheaper than long CloudWatch retention). The retention is a config value (`log_retention_days`); `config/prod.py` sets 180. Exporting logs to S3 with a lifecycle rule is the cheaper option once log volume grows. see the [retention schedule](../legal/data-retention.md).

## Alarms (SNS email)
| Alarm | Why |
|---|---|
| EC2 status check failed | host is unhealthy; the ASG replaces it, you get told |
| CPU above 80% for 15 min | time to scale |
| `/data` disk above 80% | Postgres is about to run out of space (published by the CloudWatch agent) |
| Backup older than 26 hours, or no backup metric | backups silently stopped (the sidecar publishes `HoursSinceLastBackup`; missing data counts as a breach) |
| CloudFront 5xx rate above 5% | users are seeing errors (this alarm and its topic are in us-east-1) |
| Host memory above 90% | outgrown the instance |
| Default job queue waiting over 15 minutes, or a job died (with `jobs.metrics`) | the job worker is stopped or cannot keep up; if it repeats, move it out of the API ([jobs](../modules/jobs-notify.md)) |

## Dashboard
Each environment has one CloudWatch dashboard, `<prefix>-overview` (for example `tsp-prod-overview`), so after an alarm email there is one page to open:

- **Alarms**: every alarm in the region, with its state.
- **Host (%)**: CPU, memory and `/data` disk.
- **API requests, 5xx and latency**: requests, server errors, and p50 and p95 latency in five-minute steps, read from the API's JSON request log with Logs Insights, so the API sends no extra metrics.
- **Slowest and most failing routes**: a table of method and path by p95 latency, with request and error counts.
- **Hours since the last backup** when backups are on, and the default job queue, vector search and the crawl render worker when their metrics are on.

The first three dashboards in an account are free. The two log widgets run a Logs Insights query each time someone opens or refreshes the dashboard, charged by the log data scanned (about half a US cent a GB); at stage-0 volumes that is a fraction of a cent a view. Set `dashboard=False` in the environment's config to leave it out. The CloudFront error rate stays on its own alarm in us-east-1.

## Budgets
An AWS Budget for the monthly limit you choose, alerting at 50, 80 and 100% (actual) and 100% (forecast), plus Cost Anomaly Detection. The cost drivers to watch are public IPv4, NAT (not used), CloudWatch logs, data transfer out, and SES/SMS volume.

## Tracing and error tracking (optional, off by default)
`tsp-telemetry` (`tsp.telemetry`) adds OpenTelemetry tracing and an error-tracker hook to the API and the job workers. Both stay off until you turn them on, and while off they cost nothing and add nothing to the CloudFormation templates.

**What gets traced.**
- Every API request is one span named after its route template (`GET /api/items/{item_id}`), with the method, path, status, route and request ID. A request that arrives with a W3C `traceparent` header joins the caller's trace. Query strings and bodies are never recorded, because they can carry tokens and personal data.
- Every job attempt is one span (`job <name>`) with the job's ID, name, queue and attempt. `enqueue()` saves the current trace with the job (the `trace_context` column, migration `jobs_0003`), so the job's span links back to the request that queued it. The link starts a new trace rather than joining the old one, because a job can run minutes later.
- The JSON request log line gets a `trace_id` field while tracing is on, so a CloudWatch Logs Insights query can jump to the trace.
- Your own code can add spans with `with tsp.telemetry.span("score story", attributes={...}):`. Without the `otel` extra, or with tracing off, this is a no-op.

**What gets reported to the error tracker.** Unhandled exceptions in the API (not 4xx errors) and the final failure of a job (not the retries before it, which are expected), each with the request ID or job name and the trace ID. Sentry's own automatic integrations stay off, so it receives only these, without request bodies or headers. Stack frames go without their local variables, which could hold tokens, keys or request data, and no user data is attached. Exception messages and the code lines around each frame still go, so keep secrets out of exception messages. Any other tracker plugs in with `tsp.telemetry.add_error_reporter(fn)`, where `fn(exc, context)` is called for each error.

**Turn it on in AWS.** In `config/prod.py` (or `dev.py`), then deploy:

```python
from tsp.infra import TelemetryConfig

telemetry=TelemetryConfig(
    tracing=True,
    otlp_endpoint="https://otlp.example.com",  # your tracing backend's OTLP/HTTP URL
    otlp_headers_secret=True,  # if the backend needs an API key
    sample_ratio=0.1,  # share of new traces kept
    error_tracker=True,
)
```

- Tracing sends OTLP over HTTP straight from the API container to any backend that accepts it (Grafana Cloud, Honeycomb, a self-hosted collector, or an ADOT collector in front of X-Ray). There is no collector sidecar, so no extra memory on the host.
- When the backend needs an API key, create the Secrets Manager secret `/<prefix>/observability/otlp` with a field `headers` holding the value of `OTEL_EXPORTER_OTLP_HEADERS` (for example `x-api-key=...`).
- For the error tracker, create `/<prefix>/observability/error-tracker` with a field `dsn` holding the Sentry DSN (GlitchTip and other Sentry-compatible trackers work too).
- `<prefix>` is the environment's prefix, as for the other secrets (`/tsp-prod/...`). Create the secrets by hand before the deploy so the keys never pass through CloudFormation.
- The error tracker and the tracing backend see stack traces, exception messages, paths and request IDs, which can contain personal data. Add them to your [sub-processors](../legal/subprocessors.md) before you turn them on, and pick a region that fits your [retention schedule](../legal/data-retention.md).

**Turn it on anywhere else** with environment variables:

| Variable | Meaning |
|---|---|
| `TSP_TRACING` | `off` (default), `otlp`, or `console` (print spans to stdout, for local debugging) |
| `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_EXPORTER_OTLP_HEADERS` | where OTLP traces go, read by the OpenTelemetry exporter itself |
| `OTEL_SERVICE_NAME` | service name on the spans (default `tsp-api`, or `tsp-jobs` for the standalone worker) |
| `TSP_TRACE_SAMPLE_RATIO` | share of new traces kept, 0 to 1 (default 1 in code; the CDK config defaults to 0.1). A request that arrives with a sampled parent is always kept. |
| `TSP_TRACE_AUTO` | `1` (default) or `0`: with tracing on, also trace every SQL statement and outgoing `httpx` request |
| `TSP_ERROR_TRACKER` | `off` (default) or `sentry`, which needs `SENTRY_DSN` |

The sample API's image installs `tsp-telemetry[otel,sentry]`, so turning either on is a configuration change, not a rebuild. A product built on the kit installs the extras it uses. A bad value (an unknown `TSP_TRACING`, a ratio outside 0 to 1, `sentry` without a DSN) stops the app at start-up rather than running without telemetry.

**Database and HTTP calls.** With tracing on, every SQL statement and every request sent with `httpx` gets a client span under the request or job that made it, with no code change and no extra package (`tsp.telemetry.auto`, #84). A query span (`SELECT tsp`) carries the database, the operation and the statement text, never its bound parameters. An HTTP span (`POST api.stripe.com`) carries the method, host, path and status, never the query string, and a 5xx answer marks it as an error. No trace headers are added to outgoing requests, since most go to third parties. Set `TSP_TRACE_AUTO=0` to keep only the request and job spans, for example when a backend charges by span.

**Not included.** Metrics and dashboards beyond the CloudWatch alarms above. FastAPI's own built-in telemetry exports nothing unless you set a global OpenTelemetry provider or `FASTAPI_OTEL_AUTO_CONFIGURE=true`.
