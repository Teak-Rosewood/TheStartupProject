# `tsp.trends` — interest signals and a daily candidate list

Collects interest signals for a set of topics, scores them against a 28-day baseline, and writes a daily list of candidates for an editor to pick or dismiss. The examples use food topics; nothing in the package is specific to them. Plan: [docs/plans/K7-trends.md](../plans/K7-trends.md). Builds on [`tsp.sources`](sources.md) and `tsp.crawl`.

## Pieces

| Piece | What it does |
|---|---|
| `tr_topics` | What to watch: key, label, keywords, languages, regions, active. Added with `TrendsService.upsert_topic`. |
| `Signal` plug-ins | `collect(ctx, topics, since)` returns points (time, value, topic). Stored in `tr_signals`. |
| Scorer | Turns stored points into a score per topic (maths in `tsp.trends.scorer`, no I/O). |
| `tr_candidates` | The editor's list for a day: label, score, per-signal components, status `new`, `picked` or `dismissed`. |

**Row-level security.** `tr_topics`, `tr_signals`, `tr_candidates` and `tr_topic_changes` have the shared organization policy (migration `trends_0003`): a transaction sees only the rows of the organization set with `tsp.db.scope_org`. `TrendsService` scopes each session to the organization it is given, and finding the organizations to collect for and pruning old signals look across them. `CustomFeedSignal` counts only the organization's own sources and the platform's. A signal of your own that reads the database gets the organization as `ctx.org_id` and must scope to it. Rollback: downgrading `trends_0003` drops the policies and touches no data.

## Built-in signals

- `FeedVolumeSignal(feeds)`: items per hour in RSS/Atom feeds whose title matches a topic's keywords.
- `GdeltVolumeSignal()`: coverage volume per topic from the free GDELT DOC API (no key). The query is built by `gdelt_query(keywords)` (one keyword bare, several as `("a" OR "b")`, since GDELT refuses parentheses around a single term). The response parser follows GDELT's documented `timelinevol` format but has not been run against the live service.
- `SearchTrendsSignal(rungs)`: search interest, cheapest method first. Each rung is tried in order and the first that answers wins, like the K1 ladder. `scrape_rung(url_for_region, regions)` reads a public "trending searches" RSS through `tsp.crawl` (robots.txt, limits, SSRF guard); add your own API rung after it for when the page is blocked.
- `CustomFeedSignal(source_key, stream)`: counts items a `tsp.sources` stream stored per hour, matched to topics by keyword in the item title, or by your `classify(title, metadata)` hook.
- `EmergingTermsSignal(feeds)`: phrases (1-3 words) that recur in feed titles and match no topic. They are stored with no topic and become candidates labelled with the phrase. When a shorter phrase only appears inside a longer one, the longer one is kept.

Write your own by implementing `name` and `collect`. A signal that raises is logged and skipped; the others still run.

Each run re-reads the last day and replaces what it had stored for that period. A source that only lists its latest items (the feed, emerging-term and search-trend signals) keeps the larger of the stored and the new reading for each hour instead, so items that have left a feed are still counted. Set `rolls_off = True` on a signal of your own that reads such a source.

## Scoring

For each topic, signal and region (the `region` of each point; `""` when a signal has none), the value for a day is the sum of its points in the 24 hours ending at the end of that UTC day, each halved for every 12 hours of age, so a burst this morning outweighs the same burst last night. The z-score compares that with the same measure for each of the previous 28 days. Details that matter:

- Fewer than 7 days of history gives no score, not a guess. Days before a signal's first point are treated as unknown, not zero, so a new signal does not look like a spike.
- The spread has a floor of 10% of the mean (at least 1), so a flat history does not turn a tiny change into a huge score. Scores are capped at 10.
- A candidate's score is the weighted sum of the **positive** z-scores (`TrendsConfig.weights`, default 1 each). A quiet signal does not cancel a loud one.
- **Per-region weights.** `TrendsConfig.region_weights = {"IN": {"google_trends": 2.0, "gdelt_volume": 0.5}}` weighs a signal differently for candidates of that region (regions compare without case); a signal the region does not set uses `weights`, then 1.0. `tsp.trends.config_from_dict(json)` builds the config from plan config and raises for an unknown setting or a weight that is negative or not a number.
- **Explaining a score.** `scorer.explain(z, weights, region_weights, region)` and `TrendsService.explain(session, org, candidate_id)` list each signal's z-score, the weight used and where it came from (`region`, `default` or `fallback`), what it contributed and whether it counted, biggest first, with a one-line `summary`. `GET /orgs/{org}/trends/candidates/{id}/explain` returns it (`ExplainOut`) next to the score the candidate was stored with; it uses the weights in force now, and `config_changed` says when they differ from the stored score.
- Only candidates at or above `min_score` (default 2) are written, at most `max_candidates` (50).
- Each region is scored on its own, so a spike in one country is not diluted by a large, flat series in another, and a topic trending in two regions is two candidates (`region` on each candidate, in the API and admin).
- Near-identical labels in the same region are merged, keeping the highest score and the larger value of each signal. With an `embed` function (texts to vectors, for example the `tsp.vector` embedder) similarity is cosine at 0.9; without one, labels merge when their words are identical.

Re-running a day's scan refreshes the scores of candidates still `new` and never touches picked or dismissed ones. `notify(org_id, day, new_candidates)` is called only for candidates the scan created, so a re-run does not notify twice.

## Jobs, API, admin

- `register_jobs(registry, service)`: `trends.collect` hourly (every signal for every organization with active topics; each collect re-reads the last day and replaces the overlap rather than double counting), `trends.scan` daily at 05:00 UTC for the day just ended, `trends.prune` daily (signals older than `keep_days`, default 60).
- `build_router(service, account, org_member, session)`: `GET /orgs/{org_id}/trends/candidates?day=`, `POST .../candidates/{id}/pick` and `/dismiss` with an optional note. A decision is final (a second one gets 409), scoped to the organization, and written to the audit log.
- **Merging and splitting topics.** `merge_topics(session, org, ["air-fryer", "airfryer"], "fryers", user, label=)` folds topics into one (created when new): their signals and candidates now belong to it (each signal keeps its origin in `attrs.from_topic`, so the volumes of the merged topics add up in the scores), their keywords, languages and regions are added, and the sources stay in the table, switched off. `split_topic(session, org, "food", {"ramen": ("Ramen", ["ramen"]), "pizza": ("Pizza", ["pizza"])}, user, keep_original=False)` makes new topics from one: signals recorded so far go to the part whose keyword appears in the text that matched (`attrs.query`, else `attrs.label`) when exactly one part matches, and the rest stay with the original, so nothing is lost; the original is switched off unless `keep_original` (then it keeps the keywords the parts did not take). Both write `tr_topic_changes` (migration `trends_0004`, with the organization policy) and the audit log; `topic_changes()` lists them newest first. Routes, for owners and admins: `POST /orgs/{org_id}/trends/topics/merge`, `POST .../topics/{key}/split`, and `GET .../topic-changes` for members. Neither can be undone by a button: merge the parts back to reverse a split.
- **Weekly report.** `weekly_report(session, org, monday)` builds the "what moved" report for a UTC week: the stories that trended (best score, days, latest decision), topics that rose or fell against the week before (`min_change` 25%, and one of the weeks at least `min_volume` 10), new terms (emerging terms with no volume the week before), and what editors picked. `report.to_json()` is plain data and `report.to_markdown()` is for people. `register_jobs(registry, service, report_sink=sink)` adds `trends.weekly_report` (daily 06:30, builds on Mondays for the week just ended, `{"force": true, "week": "2026-02-23"}` runs it by hand); without a sink it is not registered. The sample worker writes `reports/trends/<org>/<week>.json` and `.md` to its object store.
- `tsp.trends.admin` (extra `admin`): read-only views of topics, signals and candidates.

## Setup

`upgrade(url, app_migrations, modules=["tsp.trends"])`. Build `TrendsService(db, http, signals={...}, config=TrendsConfig(...), embed=..., notify=...)` where `http` is a `tsp.crawl.HttpFetcher`. Email the editors from `notify` with `tsp.notify`; the service does not depend on it.

## Limits

- The first scan after setup has little history, so scores appear only once 7 days of points exist.

## In the sample worker

`python/apps/worker` runs these jobs with a `CustomFeedSignal` over its sample source (feeds and GDELT only when configured) and a `notify` hook that keeps each new topic candidate's score as the graph series `trends.<topic>`; see its [README](../../python/apps/worker/README.md).
