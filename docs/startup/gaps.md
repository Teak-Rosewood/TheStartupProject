# What this kit covers, and what is missing

Last updated 2026-12-23. "Planned" items are scheduled in the order listed in the [roadmap](../roadmap.md). A full review of what is missing is in the [October 2026 project review](../review-2026-10.md).

| Area | Status | Where |
|---|---|---|
| AI: multi-provider LLM client, router, OpenAI-compatible server | done | `python/packages/ai`, [docs/modules/ai.md](../modules/ai.md) |
| AWS backend: edge, compute, auth, SQL, NoSQL, cache, CI/CD, runbooks | built, awaiting first live deploy | [docs/aws](../aws/README.md) |
| Repo hygiene: license, security policy, contributing, templates, secret/dependency scanning | done | repo root, `.github/` |
| Legal templates | done (needs your details and a lawyer) | [docs/legal](../legal/README.md) |
| Startup guides (this folder) | done | here |
| Consent records, data export and deletion, audit log | done | `tsp.audit`, `tsp.compliance`, [docs](../modules/compliance.md) |
| Users, organizations, roles, invites, customer API keys | done | `tsp.accounts`, [docs](../modules/accounts-admin.md) |
| Admin console with separate MFA login | done (needs a live check) | `tsp.admin`, [docs](../modules/accounts-admin.md) |
| Payments for India (Razorpay), GST invoices, credits ledger, Stripe, marketplace splits | built and tested against recorded payloads; needs a gateway test-mode run | `tsp.payments`, [docs](../modules/payments.md) |
| Background jobs, email, push, SMS, in-app | built and tested; needs SES setup and a live send | `tsp.jobs`, `tsp.notify`, [docs](../modules/jobs-notify.md) |
| Landing page, SEO, waitlist, events, attribution, referrals, metrics | built and verified, with Lighthouse checks in CI; needs your copy and a real OG image | `js/packages/landing`, `tsp.growth`, [docs](../modules/growth.md) |
| Customer support desk: tickets, internal notes, assignment, response targets | built and tested; not mounted in the sample API | `tsp.support`, [docs](../modules/support.md) |
| Feature flags, kill switches, file uploads, AI gateway with usage metering | built and tested; needs live check, and a running ClamAV daemon (`ClamdScanner`) if you accept untrusted files | `tsp.flags`, `tsp.storage`, `tsp.metering`, [docs](../modules/product-ops.md) |
| Web app (sign-in, orgs, billing, settings, API keys) and mobile starter | web app built, tested and bundled; mobile is type-checked and bundled in CI, not yet built as a native app or run on a device | `js/packages/web-app`, `js/packages/mobile` |
| Embeddings, vector search, RAG, retrieval and grounded chat in the AI gateway | built and tested against a local pgvector; not yet deployed | `tsp.vector`, [docs](../modules/vector.md), [docs/aws/17](../aws/17-vector-search.md) |
| Web crawling into vector search, browser render worker, live web tools | built; the render worker renders a page every night in CI but has not run in AWS | `tsp.crawl`, [docs](../modules/crawl.md), [docs/aws/18](../aws/18-web-ingestion.md) |
| Content platform: source connectors, knowledge graph, AI workflows with evals, editorial CMS with complaints desk, paywall, reader polls and moderated takes, trend signals, languages and distribution | built and tested with fakes and saved pages | [sources](../modules/sources.md), [graph](../modules/graph.md), [pipeline](../modules/pipeline.md), [cms](../modules/cms.md), [paywall](../modules/paywall.md), [engage](../modules/engage.md), [trends](../modules/trends.md), [i18n](../modules/i18n.md), [distribute](../modules/distribute.md) |
| Tracing, error tracking, browser and load tests, dashboards and alarms | built; tracing and error reports not yet sent to a real backend | `tsp.telemetry`, [docs/aws/08](../aws/08-observability.md) |
| Outbound webhooks, API reference, TypeScript client | built; releases carry the JS packages from 0.4.0, and they are not published to npm | [jobs and notifications](../modules/jobs-notify.md), [API reference](../api/reference.md) |
| Row-level security on every tenant table, cross-region backup copies | built; the disaster-recovery drill has not run against a real account | [status](../status.md), [runbooks](../aws/12-runbooks.md) |

## Known gaps in the repo today
- The first live deployment has not happened; runbooks and costs are unverified against a real account. [Status](../status.md) keeps the current list of what is built, what has met only fakes, and what is known to be broken.
- Production keeps CloudWatch logs 180 days, which Indian CERT-In directions expect for security-relevant logs **(verify)**; the dev stage keeps 14 (`python/apps/infra/config/`).
- The web app and landing site have never been served from a real CloudFront distribution.
- No penetration-test guidance beyond the checklist. SOC 2 / ISO 27001 [evidence collection](../modules/compliance.md#audit-evidence) covers what the product can show about itself; the policies and reviews an auditor also asks for are yours to write.
- The web app's Hindi text is machine-drafted and not yet reviewed by a Hindi speaker. A status page is yours to set up on a hosted service; set `STATUS_URL` and the site and app link to it ([support and ops](06-support-and-ops.md#status-page-and-uptime)).

## Not covered at all (decide deliberately)
A CRM, accounting software integration beyond CSV export, WhatsApp Business messaging, a data warehouse or BI tool, and accessibility audits beyond the landing template defaults.
