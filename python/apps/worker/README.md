# Sample worker (`tsp-worker-app`)

A small app that puts the five libraries the sample API does not mount to work as scheduled jobs, so each one runs somewhere and you can see how they feed each other:

```
tsp.sources ──items──▶ tsp.trends ──new candidates──▶ tsp.graph (series trends.<topic>)
     │                                                     ▲
     └──────────────items──────────────────────────────────┘ (documents, recipe entities, "about" topics)

tsp.cms (published items) ──▶ tsp.distribute (sitemaps, robots.txt, share cards, weekly newsletter)
                         └──▶ tsp.i18n (which strings and items still lack a language)
```

The example content is recipes, like the libraries' own examples. Nothing here is specific to recipes: swap the connector, the topics and the entity kind.

## Jobs

| Job | When (UTC) | What it does |
|---|---|---|
| `sources.dispatch` | every 5 min | queues `sources.sync` for each enabled source whose own schedule is due |
| `sources.check`, `sources.reconcile` | daily 03:00, 04:00 | robots.txt and terms checks; strategy comparison (Mondays) |
| `graph.ingest` | every 15 min | each new source item becomes a graph document and an entity (`recipe`), linked `about` each trends topic its title matches; a changed item updates its document |
| `trends.collect` | hourly | every signal for every organization with topics |
| `trends.scan` | daily 05:00 | yesterday's candidate list; each new topic candidate's score is also kept as a daily observation of the graph series `trends.<topic>` |
| `trends.prune` | daily 06:00 | signal points older than 60 days |
| `trends.weekly_report` | daily 06:30, builds on Mondays | last week's "what moved" report, saved as `reports/trends/<org>/<week>.json` and `.md` |
| `distribute.site` | hourly | `robots.txt`, `sitemap.xml`, `sitemap-<lang>.xml` and `sitemap-news.xml` under `site/` in the object store, from the organization's published CMS items |
| `distribute.cards` | hourly | a share card per published item and language (at most 200 new per run), stored under a key that changes with the text |
| `distribute.digest` | daily 07:00, sends on `DIGEST_WEEKDAY` | the week's published items to every address that opted in to marketing mail (`email_preferences`); consent, suppression and the unsubscribe link are checked again at delivery |
| `i18n.report` | daily 04:30 | `reports/i18n/<day>.json`: interface strings each site language lacks and published items without every language; logged as a warning when anything is missing |
| `notify.send_email` | when queued | delivers the newsletter (standalone worker only) |

Trends listens only to what the sources stored (`CustomFeedSignal`), so nothing in the default setup calls an outside service except the sources' own fetches. Add RSS or Atom feeds with `TRENDS_FEEDS` and GDELT with `TRENDS_GDELT=1`.

## Run it

```bash
cd python
createdb worker   # a database of its own; see "Where it runs"
export DATABASE_URL=postgresql://postgres:test@127.0.0.1:55432/worker
uv run tsp-worker migrate          # the tables of every library it uses
uv run tsp-worker seed             # sample/sources.csv and sample/topics.csv for WORKER_ORG_ID
uv run tsp-worker jobs             # every job and its schedule
uv run tsp-worker run-job graph.ingest
uv run tsp-worker run-job distribute.digest --payload '{"force": true}'
uv run tsp-worker run              # until Ctrl-C or SIGTERM
```

The sample source points at an invented site, `https://recipes.example.com`. Set `SAMPLE_RECIPES_URL` and the row's `url` to a site you may crawl, or write your own connector (see [docs/modules/sources.md](../../../docs/modules/sources.md)) and list its key in `WORKER_SOURCES`.

## Settings

| Variable | Default | |
|---|---|---|
| `DATABASE_URL` | (required) | |
| `MIGRATION_DATABASE_URL` | (none) | the schema owner, for `migrate` only; with it, `migrate` then makes the `DATABASE_URL` user an ordinary role with row access only, so row-level security binds |
| `WORKER_ORG_ID` | `sample` | the organization whose topics, graph and published items the jobs use |
| `SITE_URL`, `SITE_NAME` | `http://localhost:8000`, `Sample site` | for sitemaps, cards and the newsletter |
| `SITE_LANGUAGES`, `SITE_DEFAULT_LANG` | `en,hi`, the first language | |
| `SITEMAP_PAGE_SIZE` | `50000` | URLs per sitemap file; longer language lists are split into pages. |
| `WORKER_SOURCES`, `WORKER_SOURCE_STREAM` | `recipes-sample`, `recipes` | sources that feed the graph and trends |
| `TRENDS_FEEDS`, `TRENDS_GDELT` | none, off | extra trends signals |
| `PAYWALLED_TYPES` | none | CMS item types marked as gated in structured data |
| `TSP_WORKER_DIR` or `TSP_WORKER_BUCKET` | `./worker-data` | generated files (site files, cards, reports); local folder or S3 |
| `TSP_SOURCES_BUCKET` | `<TSP_WORKER_DIR>/sources` | raw source files in S3 |
| `TSP_SOURCES_SECRET_<NAME>` | | API keys for source strategies, as in `tsp-sources` |
| `CACHE_URL` | none | Valkey for the sources' rate limiter and robots.txt cache |
| `DIGEST_WEEKDAY` | `0` (Monday) | |
| `I18N_DIRS` | none | your own `<dir>/<lang>/messages.po` catalogs |
| `SES_FROM` and the other email variables | log only | as in the sample API |
| `TSP_TRACING`, `TSP_ERROR_TRACKER` | off | [08 Observability](../../../docs/aws/08-observability.md); spans are named `tsp-worker` |

## Where it runs

A `tsp.jobs` worker claims only jobs it has a handler for and leaves the rest queued for another worker. Run this worker one of three ways:

- **On a database of its own** (development, a demo): `tsp-worker migrate`, then `tsp-worker run`. `migrate` does not work on the API's database, whose migration history it does not know.
- **Inside your product's worker**: call `tsp_worker.composition.register(registry, build(settings, db))` on the registry your API or `tsp-jobs worker` already runs, add `tsp.sources`, `tsp.trends` and `tsp.graph` to `TSP_MIGRATE_MODULES` and to the app's dependencies, and leave out `build_registry` (the API already registers email delivery).
- **Beside the API, on its database**: add the same three modules to the API's `TSP_MIGRATE_MODULES` and dependencies so the API creates their tables, then `tsp-worker run` with the API's `DATABASE_URL` (never `migrate` there). Both workers run email delivery jobs, so give this one the API's email settings, or it logs some of the API's emails instead of sending them. Upgrade the API's worker first: older workers claimed every job and marked ones they had no handler for as dead.

`apps/worker/Dockerfile` builds its image (from `python/`). The CDK app can run that image beside the API on AWS, off by default: see [02 Compute](../../../docs/aws/02-compute.md#the-sample-worker).
