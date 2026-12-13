# Changelog
Format: [Keep a Changelog](https://keepachangelog.com). Versioning: [SemVer](https://semver.org).

## Unreleased

### Security
- Row-level security on the remaining tenant tables: the CMS (`cms_0005`: items, versions, variants, check results, reviews, corrections, disclosure templates, windows), the paywall (`paywall_0002`), pipeline runs, steps and events (`pipeline_0003`) and usage records (`metering_0002`). Each service scopes its own sessions, and the sweeps (scheduled publishing, review lifecycle, window flags, paywall purge) and compliance export and erasure see every organization. Code that queries these tables directly must call `tsp.db.scope_org` or `scope_all_orgs` first once the app runs as an ordinary database role. The cms, paywall, pipeline and metering test suites now run entirely as such a role.
- The crawler's monthly page cap counts usage through `tsp.metering.usage_count`, so it keeps working under row-level security instead of counting zero pages.
- Row-level security on every engage table (migration `engage_0003`): polls, poll answers, read receipts, streaks, points, badges, onboarding steps and takes show a transaction only the organization it is scoped to. The engage services scope themselves; code that queries `en_*` tables directly must call `tsp.db.scope_org` or `scope_all_orgs` first once the app runs as an ordinary database role. The engage test suite now runs entirely as such a role.
- Locked dependencies with known vulnerabilities upgraded: filelock 4.5.3 (was 4.2.10, about 30 advisories fixed in 4.3.0) and lxml-html-clean 0.4.7 (was 0.4.5). The weekly `security` audit passes again.

### Added
- Browser end-to-end tests: new `@tsp/e2e` package in `js/packages/e2e` with Playwright tests that drive the built web app in Chromium against the real API and Postgres. They cover hosted sign-in (deep links, reload, sign-out, tokens kept in sessionStorage), checkout (a credit pack, the Pro subscription, closing the payment form) and the editor screens (writing, submitting, the two-person approval rule, approving and publishing from the review queue, asking for changes). Stand-ins for the Cognito hosted login and Razorpay (API, `checkout.js`, signed webhooks) live in `stub/server.mjs`. The new `e2e` workflow runs them and keeps the report and traces of failed tests.
- `RAZORPAY_API_BASE` points the Razorpay provider at another API address, for test stand-ins; plain http is accepted only on localhost.
- Reader components: new `@tsp/reader` package in `js/packages/reader` with `ArticlePage` (title, summary, byline, dates, disclosure blocks, body blocks rendered as text only, the public corrections log, a paywalled-preview slot, reading progress for the reading receipt), the before/after position poll (`PollCard`, `PollList`, `usePolls`, `PollResults` with histograms and the mean shift, hidden below `min_k`) and readers' takes (`Takes`: by side, paged, a form that explains why a reader cannot submit yet and shows a new take as pending review). `ReaderApi` calls the engage and corrections routes through the generated client. Every visible string can be replaced through `labels`. The `js` workflow typechecks and tests it.
- Typed responses for the readers' engage routes (`GET /engage/polls`, poll answers and aggregates, receipt pings, onboarding, take eligibility, submitting, appeals and the public takes list) and the public corrections log, so the generated API client names their shapes. The JSON is unchanged, except that each poll from `GET /engage/polls` now also carries the reader's own answers (`mine.before`, `mine.after`), so a page knows which one to ask for (`Polls.answers`).
- CMS editor API: `GET /cms/items` lists an organization's items (filter by `state`, paged with `limit` and `offset`) and `GET /cms/items/{id}/versions/{version_id}` reads one version's full content; `CmsService.list_items` and `version` back them. The generated API client includes both.
- Web app: CMS review queue and story list (`/app/orgs/{org}/stories`, `/app/orgs/{org}/review`) and a review screen where owners and admins approve, send back with a reason, or publish (with a note for readers when the story was already published); checks that block a publish are listed. A story editor (`/app/orgs/{org}/stories/new` and `/app/orgs/{org}/stories/{id}`) creates stories (the slug follows the title), edits title, summary and text (blank lines between paragraphs, `## ` for headings; other block types are kept), records who wrote it with the AI disclosure readers see, saves each edit as a new version and submits for review. The screens call the API through the generated client.
- Generated TypeScript API client: new `@tsp/api-client` package in `js/packages/api-client`, built from the sample API's OpenAPI schema. `python -m tsp_api.openapi` exports the schema with every optional router on and the environment ignored (the internal render-worker routes stay out, and so do routes another route shadows), openapi-typescript turns it into types, and `createApiClient` calls the API through openapi-fetch with the session's bearer token; `unwrap` returns the body or throws `ApiError`. `make api-client` regenerates both files; the new `api-client` workflow (and a test in the API suite) fails when they no longer match the API. The web app depends on it (`src/client.ts`).
- Observability: new `tsp-telemetry` package with optional OpenTelemetry tracing and an error-tracker hook, off by default ([docs/aws/08](docs/aws/08-observability.md)). With `TSP_TRACING=otlp` every API request is a span named after its route (joining an incoming `traceparent`), every job attempt is a span linked to the request that enqueued it, and request log lines carry a `trace_id`. `TSP_ERROR_TRACKER=sentry` reports unhandled API errors and final job failures; `tsp.telemetry.add_error_reporter` plugs in any other tracker. In AWS, `EnvConfig.telemetry` turns either on with environment variables and Secrets Manager references only; with it off, the templates are unchanged. The sample API image installs the `otel` and `sentry` extras.
- `tsp.jobs` stores the enqueuing request's trace headers in a new nullable `trace_context` column (migration `jobs_0003`). Run the migration before deploying.
- Dev environment: `python/apps/infra/config/dev.py` (a `t4g.micro` host in its own account, one weekly full backup, three daily snapshots, 14-day logs, a `dev` GitHub environment for its deploy role), and `app.py` builds a `dev` stage next to `prod` on every synth. It refuses to synthesise when both point at the same AWS account. Workflows still deploy and diff `prod/*` only; [docs/aws/11](docs/aws/11-multi-env.md) lists the steps to turn dev on.
- `EnvConfig` checks that the memory limits of the containers on the host fit the instance type, so a config that ECS could never place fails at synth (`EnvConfig.host_memory_mib`).
- `DatabaseConfig.snapshot_retention` sets how many daily EBS snapshots of the data volume are kept (default 7, as before).

### Changed
- The CMS editor routes (`/api/cms/items...`) declare response models (`ItemOut`, `ItemDetail`, `VersionRef`, `NoteRef`), so their responses are typed in the OpenAPI schema and the generated client. The JSON they return is unchanged.
- The host Postgres container's `shared_buffers` is a quarter of `database.memory_mib` instead of a fixed 192 MB (unchanged for the default 768 MiB).
- `tsp.db` adds `rescope_org` and `rescope_all_orgs` (scope after writing pending changes, for code that moves between organizations in one transaction), `adopt_org` (find a row by id in any organization and scope to its own) and `org_scope` (scope for a block, then put the caller's scope back).
- Lockfile refresh with this week's minor and patch updates: pytest 9.2.0, pytest-asyncio 1.5.0, ruff 0.17.6, mypy 2.4.1, pre-commit 4.7.0, hypothesis 6.170.28, fastapi 0.165.1, uvicorn 0.55.0, httpx 0.29.0, pydantic 2.14.4, redis 8.2.0, alembic 1.20.1. Package floors are unchanged (lockfile-only, as the Dependabot rules now say).
- `security` workflow uses gitleaks-action v3.

### Fixed
- Nightly `live` workflow: the browser render checks (live test and render worker image) render a fixture page served from `python/live/fixtures` on 127.0.0.1 and check text its script writes, instead of asserting example.com's wording, which changed; the public page is checked for structure only. GDELT and trending-searches requests retry HTTP 429 with spaced backoff (honouring `Retry-After`) and skip, not fail, when still rate limited. Offline tests for these helpers run with `uv run pytest live -m offline` (#23).

## 0.2.0 — 2026-11-15
First tagged release. From here on, every release is a tag `vX.Y.Z` with one version for all packages ([ADR 0002](docs/adr/0002-versioning-and-releases.md)).

### Breaking
- `tsp.trends` scores each region separately: candidates have a `region` (migration `trends_0002`; the unique key is now day, label and region), so a topic trending in two countries is two candidates. Run the migration before deploying.
- `tsp.ai` Anthropic responses use OpenAI `finish_reason` values (`stop`, `length`, `tool_calls`, `content_filter`) instead of Anthropic's `end_turn`, `max_tokens`, `tool_use`.
- `DeltaMessage.tool_calls` is now a list of `DeltaToolCall` (streamed pieces with `index`), not `ChatToolCall`.

### Fixed
- Tool calling works with Claude: the Anthropic adapter translates tools, `tool_choice`, tool calls and tool results in both directions, streaming included, so `tsp.crawl.run_with_tools` runs on Anthropic.
- Streamed AI gateway calls are charged from the provider's reported usage (Anthropic; OpenAI with `stream_options.include_usage`) instead of an estimate.
- The API image installs every module the sample API imports (`tsp-vector`, `tsp-cms`, `tsp-pipeline`, `tsp-engage`, `tsp-paywall` were missing, so the container could not start). CI now imports the app with only its declared dependencies, and the image check fails when the container exits or never serves `/api/health`.
- Dependencies with known vulnerabilities upgraded (pypdf, twisted, virtualenv, setuptools, pillow 13, soupsieve, certifi, filelock, dnspython, brotli, nltk, opentelemetry-api); the nltk audit exception is gone.
- `deploy`, `drift`, `backup-drill` and the pull-request `cdk diff` skip until an AWS account is connected instead of failing.

### Changed
- One repository version in `VERSION`, checked by `scripts/version.py`; `release` workflow on tags.
- GitHub Actions moved off Node 20 (checkout, setup-node, setup-uv v7; configure-aws-credentials v6; CodeQL v4). Dependabot groups minor and patch updates.
- Row-level security helpers in `tsp.db` (`scope_org`, `scope_all_orgs`, `org_policy_sql`) and policies on the complaints desk tables (migration `cms_0004`); the staff console engine is scoped to all organizations.
- `tsp.engage`: staff route `POST /engage/staff/polls` (editor role) and read-only admin views for polls and takes (`tsp.engage.admin.ENGAGE_VIEWS`).
- Nightly `live` workflow: smoke tests in `python/live` against real pages (Trafilatura), Crawl4AI, Docling, SearXNG, GDELT, trending-searches feeds and the AI providers whose keys are set; builds the render worker image and renders a page in it. Failures open one issue.
- `docs/status.md` replaces the October handoff as the single status record; the README lists every package and `docs/check_modules.py` checks it.

### Added
- `tsp.crawl` (8b): safe website fetching, sources and pages, plan/fetch/refresh jobs, API, optional browser render worker with its own job queue (`tsp.jobs` queue column), CDK `CrawlConfig`.
- `tsp.ai`: multi-provider LLM client, router, verified model catalog, OpenAI-compatible server.
- AWS backend stack: `tsp.infra`, `tsp.server`, `tsp.auth`, `tsp.db`, `tsp.cache`, `tsp.nosql`, CI/CD workflows, runbooks (`docs/aws`).
- Legal templates and startup guides (`docs/legal`, `docs/startup`).
- `tsp.distribute`: newsletters, share cards with Devanagari support, structured data, sitemaps, labelled AI illustrations.
- `tsp.engage`: polls, read receipts, streaks, points and badges, onboarding, moderated takes with appeals.
- `tsp.cms` K4-C: complaints desk with deadlines and escalation, restricted-mode windows, admin views; the CMS is wired into the sample API.
- `tsp.cms` K4-B: public corrections log and RSS, review cadence with automatic freezing, `is_refreshable`.
- `tsp.i18n`: message catalogs, language negotiation, hreflang; Hindi-aware full-text search in `tsp.vector`.
- `tsp.vector`: pgvector and S3 Vectors stores, hybrid search, chunking, ingestion jobs; pgvector in the Postgres image.
- `tsp.paywall`: metered and hard paywalls with a signed anonymous meter and shared-network-safe device signal.
- Accounts, admin console, payments (Razorpay/Stripe, GST invoices), jobs, notifications, growth, flags, storage, metering, AI gateway, landing site, web app, Expo starter, and the infra to run them (`docs/modules`).
- `tsp.ai` embeddings: `client.embeddings.create`, providers for OpenAI-compatible APIs, Cohere, Google and AWS Bedrock, dims recorded by `tsp-ai verify`, and `POST /v1/embeddings` on the AI gateway (scope `embed`, meter `ai.embed`).
- `tsp.graph`: Postgres knowledge graph with multilingual entity resolution, claims with provenance, dated links and "who held it on this date" queries, cycle-safe paths, stances, versioned time series and on-demand enrichment (`docs/modules/graph.md`).
- `tsp.pipeline`: durable multi-step AI workflows on `tsp.jobs` (checkpoints, retries, per-run budgets, traces and costs, human steps, kill switch, versioned prompt registry and `tsp-pipeline prompts` CLI), plus `tsp.ai.structured` (validated JSON output with one repair retry).
- `tsp.cms` (K4-A): content items with versions and language variants, review workflow with four-eyes approval, pluggable publish checks, AI-disclosure check, scheduled publishing job, disclosure templates, editor API (`docs/modules/cms.md`).
- `tsp.ai` (K3-A): prompt caching hints and cache usage, documents with citations, `response_schema` structured output, Message Batches client with `ai.batch.collect` job in the sample API, glossary-aware `translate`; system messages now go to Anthropic's `system` field.
- `tsp.pipeline` (K3-C): eval harness (`tsp-pipeline eval`): suites of cases, exact / Python / LLM-judge scoring, comparison with the active prompt version, stored in `pl_eval_runs`.
- `tsp.crawl` (8b-D): live tools for tool calling (`web_search` via SearXNG, `fetch_url`, `run_with_tools`; results quoted as data, metered `web.search` and `crawl.page`), extraction quality set with 10 saved pages and a scorer, the `crawl.render_scale` job that starts the render worker with `ecs:RunTask`, render alarms (`TSP/Crawl` metrics), `max_render_tasks` and `render_queue_alarm_minutes` in `CrawlConfig`. `tsp.ai`: `tool_calls` and `finish_reason` are no longer dropped by `LLMClient`. Staff console views of sources and trends keep their intended identities.
- Vector search design and costs on AWS (`docs/aws/17-vector-search.md`), roadmap with phase 8 and 8b (`docs/roadmap.md`), web ingestion plan (`docs/aws/18-web-ingestion.md`), and the October 2026 project review (`docs/review-2026-10.md`).
