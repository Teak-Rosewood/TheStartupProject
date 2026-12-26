# `tsp.sources` — external data sources and connectors

A registry of external sources and a framework that fetches from each one by the cheapest allowed method first, falls back when a method fails, resumes from a cursor, and tells you when a source's rules change. Plan: [docs/plans/K1-sources.md](../plans/K1-sources.md). Depends on [`tsp.crawl`](../plans/08b-crawl.md) for safe fetching.

## The pieces

| Piece | What it is |
|---|---|
| `src_sources` row | One source: URL, licence, terms URL, allowed uses, schedule, rate limit, ordered `strategies`, monthly paid cap, `enabled`. Change rows with `tsp-sources import`, not code. |
| `Connector` subclass | Lives in your application repository. Names its `streams` and returns its strategies; `next_cursor` says how the cursor moves. Register it with `@register_connector`. |
| Strategy | One way to get the data: `open_data`, `bulk`, `scrape`, `api_free`, `api_paid`. The row says in which order to try them. |
| `SourceRunner` | Runs the strategies, stores raw bytes, upserts items, advances the cursor, records the run. |
| `SourceChecks` | Reachability, robots.txt, and a hash of the terms page. |

**Row-level security.** `src_sources` has a Postgres policy (migration `sources_0002`), and cursors, runs, items and checks follow their source. A source with an `org_id` belongs to that organization. A source without one belongs to the platform: every transaction can read it and its rows, and only a transaction scoped to every organization can change them. The runner, health checks, jobs, CLI and operator routes set their own scope. Code of your own that reads another organization's rows must scope first with `tsp.db.scope_org`, or it sees platform rows only. The policy binds only a role that is not a superuser. Rollback: downgrading `sources_0002` drops the policies and touches no data.

## Writing a connector

```python
@register_connector
class RecipesConnector(Connector):
    key = "recipes-example"          # matches src_sources.key
    streams = ["recipes"]

    def strategies(self):
        return {
            "scrape": HttpListStrategy(start_url, parse_listing),
            "api_free": JsonApiStrategy(api_url, parse_api, auth_key="recipes_api_key"),
        }
```

A complete version with saved-fixture tests is in `python/packages/sources/examples/recipes_connector.py`. The strategies you can build from:

- `HttpListStrategy(start_url, parse)`: a paginated HTML listing. You supply the start URL and a function from a `Page` to the entries and the next-page link; each entry's page is fetched as Markdown.
- `SitemapStrategy`: every URL in the source's sitemap, index files followed two levels deep, oldest `lastmod` first. A `lastmod` that is a date with no time is read again until a later day has been reached, because more pages may carry the same date.
- `BulkFileStrategy(manifest_url)`: download the files named in a JSON manifest.
- `TabularStrategy(files, id_column=..., updated_column=...)`: bulk dumps as tables; see [Bulk table dumps](#bulk-table-dumps).
- `JsonApiStrategy(url_for, parse, auth_key=...)`: a paged JSON API. The key comes from the runner's `config` and is sent only to the API's own host, never to robots.txt or to a redirect target.
- `PaidApiStrategy(inner, cost_per_item)`: wraps any strategy and bills each item against the source's `paid_cap_monthly`.

## Bulk table dumps

`TabularStrategy` reads CSV, TSV, JSON Lines (and Parquet when `pyarrow` is installed) dump files, gzip included, and yields one item per row: `external_id` from `id_column`, the row as JSON in `content`. `files` is a URL, a list of URLs (one per shard) or a function of `(ctx, stream)`; the format comes from the file name, then the content type, or `format=`. Rows without an id (or, in date mode, without a usable date) are skipped and listed in the run's error summary; a file that does not parse fails the strategy, so the next one in the source's order runs.

There are two ways to resume. With `updated_column`, each file's rows are sorted oldest first and carry `updated_at`, so the default cursor (the newest date seen) is enough and a rerun skips what is already stored. Without it the cursor is the position, `"<file>:<rows read>"`, and the connector says so: `def next_cursor(self, item, current): return row_cursor(item, current)`. In both modes an interrupted run restarts from the last committed batch, with no duplicates. Whole files are read into memory (the fetcher's `max_bytes` applies), so split very large dumps into shards of a few hundred thousand rows.
## Building a corpus in steps (`tsp-seed`)

For a first fill of a corpus (fetch, parse, normalise, embed, link, verify, snapshot...), `tsp.sources.seed` is the runner and command line, not the steps. A step is a class with a `name`, `inputs(ctx, source)` (an async iterator of `SeedItem(id, checksum, payload)`) and `process(ctx, item)` (does one unit and returns details). `run_step` keeps an append-only manifest per step and source, `<root>/manifests/<step>/<source>.jsonl`, and a `.summary.json` beside it:

- a unit already done with the same checksum is skipped, so a second run does nothing and a crashed run resumes where it stopped (a torn last line is ignored);
- a changed checksum is done again; a failed unit is recorded and the run goes on, up to `--max-failures`, and it is retried only with `--retry-failed`;
- `--dry-run` counts and writes nothing; `--limit N` does at most N units;
- `verify_counts(ctx, source, earlier, later)` lists failed units and steps that produced fewer units than the one before.

```bash
tsp-seed --steps myapp.seed:steps --root seed run parse --source in_indiacode --retry-failed
tsp-seed --steps myapp.seed:steps --root seed status
```

`--steps` names a dict (or a function returning a dict, or a list) of your step objects. The step names the sources docs use are in `tsp.sources.seed.STEP_ORDER`.

## How a sync runs

1. Load the source row; a disabled source is refused (`SourceDisabled`).
2. For each stream, start from the stored cursor (or `--since`).
3. Walk the row's `strategies` in order. A strategy the connector does not provide, or whose `available()` is false (missing key, robots disallow recorded, paid cap spent), is skipped. If one raises `StrategyFailed` (blocked, HTTP error, unreachable after retries, robots.txt disallows the listing, a rate-limit wait longer than `max_wait_seconds`), the runner tries the next. A single page that is gone (404, 410), disallowed by robots.txt or not readable raises `PageUnavailable`; the built-in strategies pass over it and name it in the run's `error_summary`.
4. Items are processed in batches (`SourcesConfig.batch_size`, default 50). In one transaction a batch stores each changed item's raw bytes at `sources/<key>/<year>/<external_id>.<ext>`, upserts `src_items` by `(source_id, external_id)`, and advances the cursor. An item whose checksum has not changed is not rewritten.
5. The cursor moves only when a batch commits. A crash repeats at most one batch, and the repeat is harmless because writes are upserts. A strategy that delivers newest first moves the cursor only when it finishes, so an interrupted run starts again instead of skipping the older items. A fallback strategy starts from the cursor the failed one left, so a connector's strategies must agree on what its cursor means.
6. The run row records `strategy_used`, counts, cost and error summary, and a `manifest.jsonl` (one line per item: new, updated or unchanged) is written next to the raw files.

Run status: `ok` when a strategy finished the stream (even after a fallback; the fallback shows in `errors` and `error_summary`), `partial` when it stopped after committing some items, `failed` when it produced nothing.

`sync(..., dry_run=True)` fetches and counts but writes nothing: no files, items, cursor or run row.

## Politeness and safety

Every network call goes through the connector context: robots.txt is checked (and its Crawl-delay honoured), the per-domain limiter in `tsp.cache` paces requests at the source's `rate_limit_rps`, 429, 5xx and dropped connections are retried, with the limiter's backoff after 429 and 503, and `tsp.crawl.safe_url` blocks private and metadata addresses, including after redirects. Strategies cannot skip these by accident.

## Health checks

`SourceChecks.check(key)` fetches the site, re-reads robots.txt (bypassing its cache) and hashes the terms page. It switches the source off (`enabled=false`) and writes an audit entry `sources.disabled` when robots.txt now disallows our crawler or the terms page changed since the last check. The first check only records the baseline. An unreadable robots.txt or an unreachable site is recorded but never disables a source, so an outage on their side does not stop your ingestion.

## Paid sources

`paid_cap_monthly` is opt-in: with no cap a paid strategy is unavailable. The runner sums this calendar month's `src_runs.cost`, a `PaidApiStrategy` stops the moment the next item would pass the cap, and each run with a cost writes one `tsp.metering` usage record of kind `sources.paid_call`.

## CLI

```bash
export DATABASE_URL=... TSP_SOURCES_CONNECTORS=my_app.connectors TSP_SOURCES_DIR=./sources-data
tsp-sources import sources.csv          # upsert rows; blank cells never wipe a field
tsp-sources list
tsp-sources check --all
tsp-sources sync --source recipes-example [--stream S] [--since X] [--strategy api_free] [--dry-run]
tsp-sources backfill --source recipes-example --since 2025-01-01
tsp-sources new city-news --url https://news.example.org [--stream items] [--dir connectors]
tsp-sources status
tsp-sources reconcile --source recipes-example --stream recipes
tsp-sources rewind --source recipes-example --stream recipes --to 2025-06-01T00:00:00+00:00 --reason "parser bug" [--apply]
tsp-sources replay --source recipes-example --stream recipes --to 2025-06-01T00:00:00+00:00 --reason "parser bug" [--apply]
```

CSV columns: `key,name,url` (required), `tier,country,languages,licence,terms_url,allowed_uses,strategies,schedule,rate_limit_rps,owner,paid_cap_monthly,notes,enabled`. List columns use `;` between values. Use `TSP_SOURCES_BUCKET` instead of `TSP_SOURCES_DIR` for S3 (install the `s3` extra). API keys: `TSP_SOURCES_SECRET_RECIPES_API_KEY` becomes config key `recipes_api_key`.

`reconcile` compares the first N items from two strategies: ids only in one, and ids whose own modification time disagrees.

**Rewind and replay.** `rewind` moves a stream's cursor back so the next run reads old items again; `replay` does that and runs the stream once. Both are a dry run unless you pass `--apply`: the dry run shows `cursor before -> after` and, for `replay`, reads from the new position and reports what a run would add or update, writing nothing. `--reason` is required, and an applied change writes a `sources.cursor_rewound` audit row (who, stream, before, after, reason) in the same transaction as the cursor. A cursor later than the current one would skip items, so it is refused without `--allow-forward`. Replaying is safe: unchanged items are not rewritten and changed ones are updated in place. In code: `rewind_cursor` and `replay` in `tsp.sources`.
**New connector.** `tsp-sources new KEY --url SITE` writes `connectors/<key>/` with a connector class (a scrape strategy and a `parse_listing` stub), sample `fixtures/listing.html` and `item.html`, and an offline test that parses the fixture. It needs no database and refuses to overwrite files. Edit the parser and fixtures for the real site, import the module through `TSP_SOURCES_CONNECTORS`, then add the CSV row printed at the top of the connector file.

## Jobs, API, admin

- `register_jobs(registry, runner, checks)` adds `sources.sync`, `sources.check`, `sources.reconcile` and `sources.dispatch`. Dispatch runs every five minutes and enqueues a sync for each enabled source whose `schedule` (`every 6h`, `daily 02:00`) is due, once per slot. Checks fan out per source once a week; reconcile runs on Mondays for sources with two or more strategies and logs differences.
- `build_router(account, session, admin)`: `GET /api/sources`, `GET /api/sources/{key}/runs`, `POST /api/sources/{key}/sync` (queues a job). All three require your `admin` dependency.
- `tsp.sources.admin` (extra `admin`) has read-only `SourceView`, `RunView` and `CheckView` for sqladmin, and `make_health_page(db)`, a "Source health" page (`admin.add_view(make_health_page(db))`, identity `source-health`) with one row per source.
- `GET /api/sources/health?window_days=7` (operator routes) and `tsp.sources.source_health(session)` give one record per source: `status`, last run, last success and the lag since it, consecutive failures, runs and error rate in the window, new items, the last error and the latest check's `reachable` and `robots_ok`. `status` is the first that fits of `disabled`, `never_run`, `failing` (last two runs failed), `stale` (a scheduled source more than one schedule interval overdue), `degraded` (last run failed or partial, or over 30% of the window's runs had errors) and `healthy`; rows come worst first.

## Setup

`upgrade(url, app_migrations, modules=["tsp.sources"])` creates the tables. The runner needs a `Database`, a `RawStore` (`LocalRawStore` or `S3RawStore`), a `Cache`, and an `HttpFetcher`.

## Limits

- Browser rendering and PDF conversion are available through `tsp.crawl` fetchers, not wired by default: pass a `ChainFetcher` with a browser as `fetcher=`.
- Reconcile compares ids and modification times, not content, because the same record fetched as HTML and as JSON never has the same bytes.

## In the sample worker

`python/apps/worker` registers these jobs with a sample recipe connector (`recipes-sample`, an invented site) and the rows in `sample/sources.csv`; see its [README](../../python/apps/worker/README.md).
