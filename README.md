# TheStartupProject

A cloneable kit of building blocks for starting a company's software: pick the modules you need and wire them into your app. Python modules install under one `tsp.*` namespace; JavaScript packages sit beside them.

| Module | Packages | Docs |
|---|---|---|
| Multi-provider LLM client, router, verified model catalog, OpenAI-compatible server | tsp-ai | [docs/modules/ai.md](docs/modules/ai.md) |
| FastAPI app factory, Cognito JWT verification, async SQL and migrations, Valkey helpers, DynamoDB helper, optional tracing and error tracking | tsp-server, tsp-auth, tsp-db, tsp-cache, tsp-nosql, tsp-telemetry | [docs/aws/13-library-modules.md](docs/aws/13-library-modules.md) |
| AWS CDK constructs: edge, server, auth, SQL, NoSQL, cache, CI/CD | tsp-infra | [docs/aws/README.md](docs/aws/README.md) |
| Users, organizations, invites, API keys; staff console with its own MFA login | tsp-accounts, tsp-admin | [docs/modules/accounts-admin.md](docs/modules/accounts-admin.md) |
| Append-only audit log; consent, data export and deletion, legal document rendering, SOC 2 / ISO 27001 evidence | tsp-audit, tsp-compliance | [docs/modules/compliance.md](docs/modules/compliance.md) |
| Razorpay and Stripe, GST invoices, credits ledger, entitlements | tsp-payments | [docs/modules/payments.md](docs/modules/payments.md) |
| Postgres job queue and schedules; email, push, SMS, in-app notifications, outbound webhooks | tsp-jobs, tsp-notify | [docs/modules/jobs-notify.md](docs/modules/jobs-notify.md) |
| Waitlist, first-party events, attribution, referrals, metrics | tsp-growth | [docs/modules/growth.md](docs/modules/growth.md) |
| Customer support desk: tickets, internal notes, response targets | tsp-support | [docs/modules/support.md](docs/modules/support.md) |
| Feature flags and kill switches, direct-to-S3 uploads, usage metering and the AI gateway | tsp-flags, tsp-storage, tsp-metering | [docs/modules/product-ops.md](docs/modules/product-ops.md) |
| Newsletters, share cards, JSON-LD, sitemaps, AI illustration labels | `tsp-distribute` | [docs/modules/distribute.md](docs/modules/distribute.md) |
| Languages (catalogs, negotiation, hreflang) | `tsp-i18n` | [docs/modules/i18n.md](docs/modules/i18n.md) |
| Vector and hybrid search, document ingestion | `tsp-vector` | [docs/modules/vector.md](docs/modules/vector.md) |
| Website ingestion: safe fetching, robots.txt, sitemaps, extraction, change detection, optional browser rendering, live web tools | `tsp-crawl` | [docs/modules/crawl.md](docs/modules/crawl.md) |
| External data sources: registry, connectors with fallbacks and cursors, terms-change alerts | `tsp-sources` | [docs/modules/sources.md](docs/modules/sources.md) |
| Interest signals and a daily candidate list for editors | `tsp-trends` | [docs/modules/trends.md](docs/modules/trends.md) |
| Paywalls (metered, hard, gift links, pay-per-item) | `tsp-paywall` | [docs/modules/paywall.md](docs/modules/paywall.md) |
| Knowledge graph: entities and aliases, claims with provenance, validity-dated links, stances, time series | tsp-graph | [docs/modules/graph.md](docs/modules/graph.md) |
| Durable AI workflows: checkpoints, retries, budgets, traces, human steps, versioned prompts | tsp-pipeline | [docs/modules/pipeline.md](docs/modules/pipeline.md) |
| Reader engagement: polls, read receipts, streaks, points, moderated takes, appeals | tsp-engage | [docs/modules/engage.md](docs/modules/engage.md) |
| Editorial backend: versions, language variants, review workflow, publish checks, scheduled publishing, disclosures | tsp-cms | [docs/modules/cms.md](docs/modules/cms.md) |
| Test helpers: a scratch database, an ordinary role so row-level security binds, builders for users, organizations and stories | tsp-testing | [python/packages/testing/README.md](python/packages/testing/README.md) |
| Web app (React), landing site (Astro), the generated API client and reader components | `js/packages/web-app`, `js/packages/landing`, `js/packages/api-client`, `js/packages/reader` | [js/README.md](js/README.md) |
| Mobile starter (Expo, not yet run on a device) | `js/packages/mobile` | [js/README.md](js/README.md) |

Planned work is in [docs/roadmap.md](docs/roadmap.md); what is built, unverified or known to be broken is in [docs/status.md](docs/status.md).

## Quick start

```bash
git clone <this repo> TheStartupProject
cd TheStartupProject/python
uv sync --all-extras
cp ../.env.example ../.env       # add the provider keys you have
uv run tsp-ai verify --env-file ../.env --free-only
```

Use it from another project:

```bash
uv add ../TheStartupProject/python/packages/ai      # or: pip install -e <path>
```

```python
from tsp.ai import LLMClient

client = LLMClient.from_env(".env", catalog="~/.cache/tsp-ai/catalog.json")
resp = await client.chat.create(model="auto", messages=[{"role": "user", "content": "Hello"}])
```

More: [Getting started](docs/getting-started.md) · [Startup guide](docs/startup/README.md) · [Legal templates](docs/legal/README.md) · [Docs index](docs/README.md)

## Layout

```
python/            uv workspace: packages/<module>/src/tsp/<module>
js/                web app, landing site, API client, reader components, mobile starter
docs/              guides per module, hosting
.github/           CI
```

## License

MIT
