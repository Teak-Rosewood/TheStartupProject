# Knowledge graph (`tsp.graph`)

A Postgres-only graph for products that need to remember **who or what is related to what, when, and on what evidence**: entities with names in several languages, claims that point at the sentence they came from, links that are valid between two dates, positions people take over time, and numeric time series that keep every revision. Examples below use products, companies and reviews; nothing in the package is specific to one domain.

Install `tsp-graph`, add `tsp.graph` to `TSP_MIGRATE_MODULES` (the migration also runs `CREATE EXTENSION pg_trgm`, which RDS and Aurora allow), and build a `GraphService(session)` per request. Every method takes an `org_id` and filters on it; tables carry `org_id` and an index on it.

**Row-level security.** Every `g_*` table has the shared organization policy (migration `graph_0002`): a transaction sees only the rows of the organization set with `tsp.db.scope_org`, or every organization's after `scope_all_orgs`. `GraphService`, `SeriesService` and `enrich_on_demand` scope their session to the `org_id` they are given (moving between organizations in one transaction is safe, because pending changes are written first), so the read-only API needs nothing more. Code of your own that queries `g_*` tables directly must scope first, or it sees no rows; the sample worker's ingest does. The policy binds only a role that is not a superuser, and the graph tests run as one. Rollback: downgrading `graph_0002` drops the policies and touches no data.

## Data model

| Table | Holds |
|---|---|
| `g_entities`, `g_aliases` | things and the names they go by (`lang` per alias; matching ignores case and Latin accents) |
| `g_documents` | sources: `source_ref`, optional `vector_document_id` (from `tsp.vector`), kind, tier, language |
| `g_claims` | a statement about an entity, with the document, `chunk_id`, quoted character range, confidence, `extracted_by` (`model@prompt-version`) and `status` (`auto`, `verified`, `rejected`) |
| `g_links` | typed edges between entities, documents or claims, valid from a date up to (not including) another; optional `evidence_claim_id` |
| `g_stances` | where a holder stood on a topic on a date (`position` from -1 to 1, or a `label`) |
| `g_series`, `g_observations` | time series; an observation is keyed by period, estimate type and vintage, so revisions never overwrite |
| `g_enrichments` | which enricher (and version) already ran on which node |

## Entities and name matching

```python
g = GraphService(session)
widget = await g.upsert_entity(org, "product", "Widget Pro", aliases=["WidgetPro", ("विजेट प्रो", "hi")])
await g.resolve(org, "widget pro max")      # exact alias match first, then trigram look-alikes
await g.resolve(org, "विजेट प्रो", lang="hi")
```

`upsert_entity` is idempotent: it finds the entity by an external id, else by an alias equal to the name (never one that holds a different value for one of the given external ids, so namesakes stay apart), merges attributes and adds aliases. `resolve` returns candidates with a score (1.0 for an exact alias, otherwise trigram similarity above `min_score`); picking between several is up to you. With `lang`, an exact alias in that language comes first. Accents are removed from Latin, Greek and Cyrillic letters only; in Devanagari and similar scripts the combining marks are vowel signs and stay.

Aliases move in and out as CSV: `export_aliases(org, kind=None)` writes `kind,name,alias,lang` rows and `import_aliases(org, csv_text)` adds them to the entity of that kind and name (creating it when new), so a file can be loaded again without harm; a file without those columns or a row without kind, name or alias raises `ValueError` naming the line.

Devanagari names also match their Latin spelling. When an alias is added, a romanised copy (`romanise`: नरेंद्र मोदी -> `narendr modi`, language `und-Latn`) is stored beside it, and `resolve` tries a Devanagari mention by its romanised form too, so "Narendra Modi", "Narender Modi" and "नरेन्द्र मोदी" all find the same entity through exact or trigram matching. The romaniser does not tell long vowels from short ones and is no transliteration standard; the romanised copies are left out of the CSV export. Entities written before this change gain the copies when their aliases are next added.

## Links that change over time

```python
g = GraphService(session, exclusive={"holds_role": "dst"})   # a role has one holder at a time
await g.link(org, ann, "holds_role", ceo, valid_from=date(2018, 1, 1))
await g.link(org, bo, "holds_role", ceo, valid_from=date(2021, 6, 1))   # closes Ann's link on that date

await g.holders(org, ceo, date(2020, 1, 1))          # [Ann]
await g.valid_at(org, ann, "holds_role", date(2021, 6, 1))   # []  (valid_to is exclusive)
```

"Latest wins" is opt-in per relation through `exclusive`: `"dst"` keeps one open link per target (one holder per role), `"src"` one per source (one group per member). A link added for an earlier date than one already there ends where the later one starts, so history can be loaded in any order, and a second link from the same day replaces the first. Other relations overlap freely. `neighbours(org, node, rels=None, depth=1, at=None)` returns edges within `depth` hops in either direction, nearest first, each edge once; `paths(org, a, b, max_hops=3)` returns the shortest routes without revisiting a node, so cycles end. Both run as recursive queries; keep `depth` and `max_hops` small (the read API caps depth at 3).

`chain(org, node, rels=("cites", "amends", "repeals", "overrules"), direction="out", max_depth=5, at=None)` follows those relations one way: `out` lists what a document cites (and what that cites in turn), `in` lists what cites it. Edges come nearest first with `depth` set, an edge reached by several routes appears once, no node is revisited on a route so cycles end, and `max_depth` is capped at 20.

## Claims and stances

`add_claim(org, subject_id, predicate, text, document_id=, chunk_id=, quote=(start, end), confidence=, extracted_by=)` stores the statement with its provenance. A claim has an object entity or an object value, not both. `set_stance` appends; `stances(org, topic_key, at=None)` returns each holder's latest stance as of a date.

## Document versions

```python
v2 = await g.add_document(org, title="Returns policy (2025)", published_at=date(2025, 1, 1))
await g.supersede(org, v1, v2)                       # from v2's published_at, else today
await g.current(org, v1)                             # v2: the version that stands now
await g.current(org, v1, at=date(2024, 6, 1))        # v1: what stood then
await g.versions(org, v2)                            # [v1, v2], oldest first
```

`supersede(org, old, new, on=None)` adds a `supersedes` link (`tsp.graph.SUPERSEDES`) from the new document to the old one, valid from `on`. An older document has one successor at a time: superseding it again from a later date closes the earlier link on that date. A document cannot supersede itself, and a link that would close a loop is refused. `current` follows the links forward to the version that stood on a date, and `versions` returns the whole chain as it stood then. Claims on an older version are kept, so a product can show what a source said at the time and still point readers to the current one.

## Time series

```python
sv = SeriesService(session)
s = await sv.upsert_series(org, "rent.city", "Average rent", unit="INR", frequency="yearly")
await sv.add_observations(org, s.id, [{"period_start": date(2020, 1, 1), "period_end": date(2020, 12, 31),
                                       "value": 100, "estimate_type": "estimate", "vintage": date(2021, 1, 1)}])
await sv.get(org, "rent.city", estimate_type="latest", as_of=date(2021, 6, 1))   # what was known then
await sv.compare(org, "rent.city", [(date(2020, 1, 1), date(2020, 12, 31)), (date(2024, 1, 1), date(2024, 12, 31))],
                 deflator_key="cpi")
```

Posting the same period, estimate type and vintage again keeps the stored value; a revision is a new vintage. When two types share a vintage, `latest` takes the `actual`. `compare` takes the last observation inside each period, and returns absolute change, percent change and compound annual growth (per year, using the period end dates) from the first period to the last. With `deflator_key` the values are first restated in the money of the first period.

`downsampled(org, key, by="month"|"quarter"|"year", agg="last"|"first"|"mean"|"sum"|"min"|"max", start, end)` regroups a series into calendar buckets (`downsample(rows, by, agg)` does it on rows you already hold): use `sum` for flows such as spend and `last` or `mean` for levels such as prices. Each `Bucket` has its start, end, value and the number of observations behind it; empty buckets are left out. `compare` also returns `steps`, the percent change from each period to the next, so a table of years needs one call.

## On-demand enrichment

An `Enricher` has `name`, `version` and `async run(ctx, target)`. `enrich_on_demand(session, org, node, enricher)` runs it once per node, enricher and version and returns `True` if it ran. The claim on the work is a unique row, so two workers never both run it; a run that raises has its writes rolled back, is marked `failed` and runs again on the next call. Bump `version` when the logic changes.

## API

`build_router(org_of, session)` mounts read-only routes under `/graph`: `GET /entities?q=`, `GET /entities/{id}/neighbours?depth=&at=&rel=` and `GET /series/{key}?start=&end=`. `org_of` is your dependency that returns the caller's organization id.

## Staff console

`tsp.graph.admin.GRAPH_VIEWS` (extra `admin`) are read-only staff console views of entities, documents, claims, links and series, for the support and superadmin roles. The sample API does not mount the graph, so a product that does passes them to `mount_admin(extra_views=...)`.

## Not built yet

## Exporting a subgraph

`export_subgraph(g, org, node, depth=1, at=None, max_nodes=500, max_edges=2000)` collects the nodes and edges around a node. Nearer edges are kept first, and an edge is kept only when both ends fit, so the export never points at a missing node. When a cap cuts something off, `truncated` is true. `to_jsonld(sub)` writes JSON-LD (one object per node, links carrying `validFrom` and `validTo`) and `to_graphml(sub)` writes GraphML for tools such as Gephi. Text is escaped in both.
## Finding duplicate entities

`duplicate_candidates(g, org, kind=None, min_score=0.6, limit=100)` lists pairs of entities of one kind that may be the same thing, best first: a shared alias or a shared external id scores 1.0, similar names score their trigram similarity. Pairs that hold different values for the same external id are left out, because they are namesakes. Entities of different kinds or organizations are never paired. Each `DuplicateCandidate` carries both entities, the score, the reason and the names that matched, and `to_csv` writes the list for a reviewer. **Nothing is merged**: a person decides, then moves links and aliases by hand.
## Checked at scale

`tests/test_graph_scale.py` generates a graph of 10,000 nodes and 50,000 edges (a ring plus four chords per node, every fifth edge ended in 2023) and compares `neighbours` (depth 2) and `paths` (three hops) with a plain breadth-first search over the same rows, with and without a relationship filter and an `at` date. The tests assert the answers, not the time.
## Where a link came from

`link(..., provenance=Provenance(source_document_id, extractor, confidence))` records the document a link was taken from, the extractor and its version, and a confidence from 0 to 1. It is kept in the link's `attrs["provenance"]` (no migration), the document must belong to the same organization, and `provenance.read(edge.attrs)` returns it from any edge. `GraphService(session, require_provenance=True)` refuses a link that lacks any of the three. `low_confidence_links(g, org, below=0.6, rel=None, include_unrated=False)` lists links under a confidence, least sure first, for a reviewer; `include_unrated` adds links with no confidence after them.

Data export/erasure hooks (graph data is per organization, so `GraphService.delete_org` is provided for organization deletion) and embedding-based `resolve`. Add them when a product needs them.

## In the sample worker

`python/apps/worker` fills the graph every 15 minutes: each fetched source item becomes a document and an entity linked `about` the trends topics its title matches, and new trend scores become series; see its [README](../../python/apps/worker/README.md).
