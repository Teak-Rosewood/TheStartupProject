# Which module do I need?

Start from what your product has to do, then follow the link to the module page. Runnable examples live in `python/examples/` where one exists.

| I need to... | Use | Read | Example |
|---|---|---|---|
| Sign users in, group them into teams, issue API keys | `tsp.accounts`, `tsp.auth` | [accounts-admin](modules/accounts-admin.md) | `python/examples/quickstart/` |
| Run a staff console | `tsp.admin` | [accounts-admin](modules/accounts-admin.md) | |
| Charge money, issue GST invoices, keep credits | `tsp.payments` | [payments](modules/payments.md) | `python/examples/quickstart/` |
| Gate content behind a paywall | `tsp.paywall` | [paywall](modules/paywall.md) | `python/examples/content_site/` |
| Write, review and publish articles | `tsp.cms` | [cms](modules/cms.md) | `python/examples/content_site/` |
| Run multi-step AI work with retries and budgets | `tsp.pipeline` | [pipeline](modules/pipeline.md) | `python/examples/content_site/` |
| Call language models from several providers | `tsp.ai` | [ai](modules/ai.md) | `python/examples/quickstart/` |
| Search your own documents, build a chatbot over them | `tsp.vector` | [vector](modules/vector.md) | `python/examples/rag_chat/` |
| Read websites and keep their text up to date | `tsp.crawl`, `tsp.sources` | [crawl](modules/crawl.md), [sources](modules/sources.md) | |
| Track people, places and claims with their sources | `tsp.graph` | [graph](modules/graph.md) | `python/examples/content_site/` |
| Run background work or scheduled jobs | `tsp.jobs` | [jobs-notify](modules/jobs-notify.md) | |
| Send email, push, SMS or webhooks | `tsp.notify` | [jobs-notify](modules/jobs-notify.md) | |
| Send a newsletter, share cards, sitemaps | `tsp.distribute` | [distribute](modules/distribute.md) | |
| Serve several languages | `tsp.i18n` | [i18n](modules/i18n.md) | |
| Polls, streaks, reader comments | `tsp.engage` | [engage](modules/engage.md) | |
| Waitlist, events, referrals | `tsp.growth` | [growth](modules/growth.md) | |
| See what readers are interested in | `tsp.trends` | [trends](modules/trends.md) | |
| Feature flags, uploads, usage metering | `tsp.flags`, `tsp.storage`, `tsp.metering` | [product-ops](modules/product-ops.md) | |
| Consent, data export and deletion, audit log | `tsp.audit`, `tsp.compliance` | [compliance](modules/compliance.md) | |
| Answer customers' questions with a ticket desk | `tsp.support` | [support](modules/support.md) | |

New to the kit? Start with [getting started](getting-started.md).
