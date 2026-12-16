# Status

The one place that says what is built, what has never met the real world, and what is known to be broken. Update it in the same pull request as the change. Last updated 2026-12-13.

## Built

Every module in the [README table](../README.md) has code, migrations (where it stores data), tests and a page under `docs/modules/`. The kit briefs in [docs/plans/](plans/README.md) (K0, 8, 8b, K1–K8) are all implemented.

Every API route declares its answer, so the generated TypeScript client (`js/packages/api-client`) types every path, parameter, request body and JSON response; `apps/api/tests/test_openapi.py` fails when a new route answers with an untyped object. Every web app screen calls the API through it: the CMS screens through `src/cms.ts`, and the account, billing and settings screens through `src/account.ts`.

The sample API (`python/apps/api`) mounts accounts, admin, compliance, payments, jobs, notify, growth, flags, storage, metering, the AI gateway, vector search, crawl, CMS, pipeline, engage and paywall. The sample worker (`python/apps/worker`, [README](../python/apps/worker/README.md)) schedules `tsp.sources`, `tsp.trends`, `tsp.graph`, `tsp.i18n` and `tsp.distribute` as jobs: fetched source items feed trends and the knowledge graph, new trend scores become graph series, and the organization's published CMS items become sitemaps, share cards, a weekly newsletter and a translation report. No sample app mounts their HTTP routes.

## Not done

- **First deploy (K0 B4)**: needs an AWS account, Google and Apple sign-in credentials and DNS ([docs/aws/00-account-setup.md](aws/00-account-setup.md)). Until the repository variables in [09 CI/CD](aws/09-ci-cd.md) are set, the `deploy`, `drift` and `backup-drill` workflows skip.
- **Dev environment** (phase 9): `config/dev.py` defines it and `cdk synth` builds a `dev` stage next to `prod`, but it is not deployed. It needs its own AWS account, a `dev` GitHub environment and a `deploy.yml` job for `dev/*` ([docs/aws/11](aws/11-multi-env.md)).
- **K6 follow-ups**: `ENGAGE_PRICE_IN` and `ENGAGE_PRICE_OUT` are placeholders (1.0 and 5.0 USD per million tokens). `ENGAGE_REQUIRE_SUBSCRIPTION=1` by default.
- **Row-level security** covers every tenant table: `vector_chunks`, `vector_collections`, `vector_documents`, the CMS (`cms_*`), engage (`en_*`), the paywall (`pw_*`), pipeline runs, steps and events, `usage_records`, `files`, the crawler's sources and pages, `ai_batches`, the billing tables (profiles, customers, subscriptions, payments, invoices, credits), and memberships, invites and API keys. Each service scopes its own sessions. The deployed API connects as its own ordinary role (`tsp_app`), which it provisions after migrating as the owner, so the policies bind there ([docs/aws/05](aws/05-sql.md#database-roles)). The API and worker suites run as such a provisioned role, and the cms, engage, paywall, pipeline, metering, storage, crawl, payments and accounts suites and the vector service tests as an ordinary role of their own. A new tenant table needs `tsp.db.org_policy_sql` in its migration; `apps/api/tests/test_row_security_coverage.py` fails until it has one. The only `org_id` table left without a policy is `events`, first-party analytics that is not tenant data (anonymous events carry no organization, and only staff metrics and the retention job read it), listed in that test with its reason.
- **Observability**: OpenTelemetry tracing for the API and job workers and an error-tracker hook exist (`tsp-telemetry`, off by default, [docs/aws/08](aws/08-observability.md)), but have not sent to a real backend. Every SQL statement and outgoing `httpx` request gets a span of its own when tracing is on. No metrics dashboards.
- **Editor UI** (web app): story list, review queue, review screen (approve, send back, publish now, schedule for later or cancel a schedule) and a plain-text story editor (paragraphs, headings, quotes and lists, in the shapes the reader components draw; other blocks such as polls and images show as a marker line that keeps them in place, and cannot be edited there). The review screen links to a compare view that marks what changed between any two versions, word by word inside a changed paragraph. A Due for review page lists published stories whose review date has passed, and a published story's review screen keeps it up to date, freezes or unfreezes it, adds a note for readers or unpublishes it. A Complaints page lists complaints by status with the deadline each is held to, opens one with its message and history to acknowledge, assign, start, note, escalate, reject or resolve it (with an optional note for readers on the story), and shows the monthly report with a CSV download. The editor opens any language of a story, starts a new language from the primary text, and the editor and review screen list the languages with a button to mark a translation ready. Browser tests (`js/packages/e2e`) cover writing, submitting, approving, publishing and asking for changes.
- **Reader components** (`js/packages/reader`): article page, before/after poll and takes, tested with fakes in jsdom only. The API serves published stories at `/api/public/cms/stories`, behind the paywall when it is on, with subscribers let through and read receipts started on serve for signed-in readers (without the paywall the route is anonymous, so receipts are still left to the product). No reader site in this repository uses the components yet.
- **Sample worker**: runs locally against a database of its own (`tsp-worker migrate`, `seed`, `run`) and is tested with saved pages and fakes. It has no container image or ECS service. To run its jobs in production, register them in the API's worker with `tsp_worker.composition.register`, or run it beside the API on the API's database (each worker claims only jobs it has a handler for); either way add `tsp.sources`, `tsp.trends` and `tsp.graph` to the API's migrations and dependencies. Newsletter recipients get the default language, because consent rows carry no language.
- Phases 10–12 of the [roadmap](roadmap.md).

## Unverified (tested only with fakes)

- The render worker image (`docker/crawl-render/Dockerfile`) is built and renders a page every night (`live` workflow), but has not run in AWS. `BrowserFetcher` (Crawl4AI) and `PdfFetcher` (Docling) have opt-in live smoke tests (`TSP_LIVE=1`, nightly `live` workflow).
- `tsp.trends`: GDELT and trending-searches parsers have opt-in live smoke tests; they have not run in production.
- CDK synthesizes and passes cdk-nag, but nothing has been deployed. The render scaler and alarms are tested against fakes.
- The web app's browser tests (`js/packages/e2e`, `e2e` workflow) run against stand-ins for the Cognito hosted login and Razorpay (API, `checkout.js`, webhooks), not the real services. Before launch, still sign in through the real user pool and make one purchase in Razorpay test mode.
- The render browser's request guard (`RequestGuard`) and egress proxy (`EgressProxy`) are tested with fakes and each checked nightly against 127.0.0.1 in the `live` workflow. Chromium sends its traffic through the proxy, which resolves names once with `safe_url` and dials the checked address, so DNS rebinding cannot reach a private address. Keeping the render subnet closed to private ranges is still good defence in depth.

## Known issues

- The library suites that touch no tenant table (audit, compliance, flags, jobs, notify and the rest) still run as the superuser test user; the API suite covers them as the app role through the composed app.
- Upgrade every job worker before enabling the render queue: a worker from before the `queue` column claims jobs from all queues.

## Running things

- Local services: `docker compose -p thestartupproject up -d postgres valkey dynamodb`. They stop by themselves now and then; if many tests skip, start them again.
- Tests: other suites drop shared tables, so give each run its own database: create one `TEMPLATE template0` and set `TSP_TEST_DATABASE_URL=postgresql://postgres:test@127.0.0.1:55432/<name>`. New test packages use a private database and uniquely named test files and helper modules (not `conftest` imports across packages).
- Gate: `make check` (ruff, the format check, mypy and pytest) and `make docs-check`, both from the repository root.
- Shared files that conflict on every merge: `python/uv.lock` (keep both sides, then `uv lock`), `python/pyproject.toml` `mypy_path`, `CHANGELOG.md`, `python/apps/api/Dockerfile` (`TSP_MIGRATE_MODULES`), `python/apps/api/tests/api_support.py` (`ALL_TABLES`).
- Every module the sample API imports must be a dependency in `python/apps/api/pyproject.toml`: the image installs only those, and CI checks the import in a package-only environment.
