# Status

The one place that says what is built, what has never met the real world, and what is known to be broken. Update it in the same pull request as the change. Last updated 2026-12-13.

## Built

Every module in the [README table](../README.md) has code, migrations (where it stores data), tests and a page under `docs/modules/`. The kit briefs in [docs/plans/](plans/README.md) (K0, 8, 8b, K1–K8) are all implemented.

The sample API (`python/apps/api`) mounts accounts, admin, compliance, payments, jobs, notify, growth, flags, storage, metering, the AI gateway, vector search, crawl, CMS, pipeline, engage and paywall. The sample worker (`python/apps/worker`, [README](../python/apps/worker/README.md)) schedules `tsp.sources`, `tsp.trends`, `tsp.graph`, `tsp.i18n` and `tsp.distribute` as jobs: fetched source items feed trends and the knowledge graph, new trend scores become graph series, and the organization's published CMS items become sitemaps, share cards, a weekly newsletter and a translation report. No sample app mounts their HTTP routes.

## Not done

- **First deploy (K0 B4)**: needs an AWS account, Google and Apple sign-in credentials and DNS ([docs/aws/00-account-setup.md](aws/00-account-setup.md)). Until the repository variables in [09 CI/CD](aws/09-ci-cd.md) are set, the `deploy`, `drift` and `backup-drill` workflows skip.
- **Dev environment** (phase 9): `config/dev.py` defines it and `cdk synth` builds a `dev` stage next to `prod`, but it is not deployed. It needs its own AWS account, a `dev` GitHub environment and a `deploy.yml` job for `dev/*` ([docs/aws/11](aws/11-multi-env.md)).
- **K6 follow-ups**: `ENGAGE_PRICE_IN` and `ENGAGE_PRICE_OUT` are placeholders (1.0 and 5.0 USD per million tokens). `ENGAGE_REQUIRE_SUBSCRIPTION=1` by default.
- **Row-level security** covers every tenant table: `vector_chunks`, the CMS (`cms_*`), engage (`en_*`), the paywall (`pw_*`), pipeline runs, steps and events, and `usage_records`. Each service scopes its own sessions, and the cms, engage, paywall, pipeline and metering test suites run as an ordinary role. A new tenant table needs `tsp.db.org_policy_sql` in its migration. It only binds a database role that is not a superuser, so run the app as an ordinary role.
- **Observability**: OpenTelemetry tracing for the API and job workers and an error-tracker hook exist (`tsp-telemetry`, off by default, [docs/aws/08](aws/08-observability.md)), but have not sent to a real backend. No metrics dashboards, and no automatic spans for database or HTTP client calls.
- **Typed API responses**: the generated TypeScript client (`js/packages/api-client`) checks every path, parameter and request body, but only the CMS editor routes, the readers' engage routes (polls, pings, onboarding, takes) and the public corrections log declare response models. Other responses (`/engage/me`, `/engage/me/submissions`, staff engage routes, complaints, paywall and the rest) are typed as plain objects until their routes declare one. The CMS screens in the web app use the generated client; the account, billing and settings screens still use the hand-written `src/api.ts`.
- **Editor UI** (web app): story list, review queue, review screen and a plain-text story editor (paragraphs and headings; other block types are kept but cannot be edited there). Not yet: scheduling, language variants, version diffs, and the review lifecycle and complaints screens. Browser tests (`js/packages/e2e`) cover writing, submitting, approving, publishing and asking for changes.
- **Reader components** (`js/packages/reader`): article page, before/after poll and takes, tested with fakes in jsdom only. The API has no public route that serves a published item; a product serves it itself (`CmsService.get_published`, the paywall decision and `Receipts.start`). No reader site uses the components yet.
- **Sample worker**: runs locally against a database of its own (`tsp-worker migrate`, `seed`, `run`) and is tested with saved pages and fakes. It has no container image or ECS service, and it cannot share the API's database as a second worker (a worker marks jobs it has no handler for as dead); to run its jobs in production, register them in the API's worker with `tsp_worker.composition.register` and add `tsp.sources`, `tsp.trends` and `tsp.graph` to the API's migrations and dependencies. Newsletter recipients get the default language, because consent rows carry no language.
- Phases 10–12 of the [roadmap](roadmap.md).

## Unverified (tested only with fakes)

- The render worker image (`docker/crawl-render/Dockerfile`) is built and renders a page every night (`live` workflow), but has not run in AWS. `BrowserFetcher` (Crawl4AI) and `PdfFetcher` (Docling) have opt-in live smoke tests (`TSP_LIVE=1`, nightly `live` workflow).
- `tsp.trends`: GDELT and trending-searches parsers have opt-in live smoke tests; they have not run in production.
- CDK synthesizes and passes cdk-nag, but nothing has been deployed. The render scaler and alarms are tested against fakes.
- The web app's browser tests (`js/packages/e2e`, `e2e` workflow) run against stand-ins for the Cognito hosted login and Razorpay (API, `checkout.js`, webhooks), not the real services. Before launch, still sign in through the real user pool and make one purchase in Razorpay test mode.
- Browser subresource requests are not filtered inside the render worker; the subnet must block private ranges and the metadata address.

## Known issues

- **Row-level security does not bind in the deployed stack yet.** The CDK stack gives the API the same `POSTGRES_USER` the database was created with, which is a superuser, and Postgres skips row-level security for superusers. The policies on every tenant table are tested against an ordinary role and work (the cms, engage, paywall, pipeline and metering suites run entirely as one), but production needs a separate non-superuser application role (created at database init, used in the API's `DATABASE_URL`, with migrations still run by the owner) before they protect anything. Do this before relying on them, and run the remaining suites as that role so a missing `scope_org` call fails a test instead of returning empty results in production.

- **Web sign-ins have no email on the API side.** The web app sends the access token, and Cognito access tokens carry no email (the infra adds no pre-token-generation trigger). So `/me` returns `email: null` for web users, `/invites/accept` refuses them (`email_unknown`), and a subscription checkout creates the Razorpay customer with an empty email. The browser tests' stand-in issues tokens the same way, so they show this; their invitation setup uses an ID token from the test process instead.
- The demo `GET /api/me` in `python/apps/api/src/tsp_api/routes.py` is never served: the accounts route at the same path answers first. The OpenAPI export describes the accounts one.
- The crawl monthly page cap can be overshot by up to (concurrency − 1) pages.
- Upgrade every job worker before enabling the render queue: a worker from before the `queue` column claims jobs from all queues.

## Running things

- Local services: `docker compose -p thestartupproject up -d postgres valkey dynamodb`. They stop by themselves now and then; if many tests skip, start them again.
- Tests: other suites drop shared tables, so give each run its own database: create one `TEMPLATE template0` and set `TSP_TEST_DATABASE_URL=postgresql://postgres:test@127.0.0.1:55432/<name>`. New test packages use a private database and uniquely named test files and helper modules (not `conftest` imports across packages).
- Gate: `cd python && uv run ruff check . && uv run ruff format --check . && uv run mypy packages apps/api/src apps/worker/src && uv run pytest`; from the repository root `make docs-check`.
- Shared files that conflict on every merge: `python/uv.lock` (keep both sides, then `uv lock`), `python/pyproject.toml` `mypy_path`, `CHANGELOG.md`, `python/apps/api/Dockerfile` (`TSP_MIGRATE_MODULES`), `python/apps/api/tests/api_support.py` (`ALL_TABLES`).
- Every module the sample API imports must be a dependency in `python/apps/api/pyproject.toml`: the image installs only those, and CI checks the import in a package-only environment.
