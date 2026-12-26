# Vector search (`tsp.vector`)

Search an organization's documents by meaning and by keyword, with the building blocks for answering questions over them (RAG). Package: `python/packages/vector`. Choice of store and costs: [17 Vector search](../aws/17-vector-search.md).

## What you get
- **Stores:** `PgVectorStore` (default; pgvector inside your Postgres, so $0 extra and one backup) and `S3VectorStore` (Amazon S3 Vectors, one index per organization and collection, for large or cold corpora). Both pass one shared test suite. The S3 backend is tested only with an in-memory stand-in; it has not been run against the real service.
- **Hybrid search:** vector top results plus Postgres full-text top results, merged with reciprocal-rank fusion (RRF, k=60). An optional re-ranker callable can reorder the merged list.
- **Ingestion:** add text or an uploaded file (`tsp.storage`); a `vector.ingest` job extracts text (plain text, Markdown, HTML; PDF and DOCX need the `parse` extra), splits it into overlapping chunks that respect headings and paragraphs, embeds them in batches and stores them. Adding the same content twice is one document, and a retried job never duplicates chunks.
- **Isolation:** every store method takes `org_id`; queries always filter on it. In Postgres, row-level security on the chunk table adds a second lock, but it binds only a database role that is neither superuser nor `BYPASSRLS`; run the app as such a role in production. The default container user is a superuser, so there RLS does nothing and the `org_id` filter is the only lock. Tests prove both.
- **Money and limits:** every indexing and search call writes `usage_records` rows (`ai.embed` with token counts, `vector.search`). A `limits` callback can cap documents and passages per plan (`vector_docs`, `vector_chunks`); the HTTP routes accept a kill switch callback (use flag `kill:vector`).
- **Compliance:** documents a user added are exported with their data and deleted (vectors included) when they delete their account. `VectorService.delete_org` removes everything an organization owns in every backend.
- **Changing the embedding model:** `request_reembed` queues a job that writes new vectors beside the old ones, switches the collection when all documents are done, then deletes the old vectors. Searches use the old model until the switch. Documents indexed while the job runs are embedded with the new model too (they can be missing from results for the moment between the switch and that catch-up), and a failed job can run again: it skips documents that already have the new vectors.

## Wire it up
```python
from tsp.vector import PgVectorStore, VectorConfig, VectorService, ai_embedder, build_router, register_jobs, register_with_compliance

service = VectorService(
    store=PgVectorStore(db),
    embedder=ai_embedder(llm_client),          # tsp.ai: client.embeddings.create(...)
    db=db,
    config=VectorConfig(dims=1024, embed_model="text-embedding-3-small"),
    reader=uploads.store.get,                  # lets the job read uploaded files
    on_status=None,                            # async (session, document): called on ready or failed
)
register_jobs(registry, service)               # vector.ingest, vector.reembed
register_with_compliance(compliance, service)
app.include_router(build_router(service, account, org_member, db_session), prefix="/api")
```
Migrate with `modules=[..., "tsp.vector"]` (creates the `vector` extension; the database image must include pgvector, see `docker/postgres`).

## Routes (under `/api/orgs/{org_id}/vector`)
| Route | Role | What |
|---|---|---|
| `POST /collections`, `GET /collections` | admin / member | create and list collections |
| `POST /documents` | member | body `{collection, text}` or `{collection, file_id}`; returns 202 and the status |
| `GET /documents[?collection=]`, `DELETE /documents/{id}` | member / admin | list with status and error; delete with vectors |
| `POST /search` | member | `{collection, query, k, filter}` returns passages with title, source and score |

Customers' applications search with an API key through the AI gateway instead: `POST /api/v1/retrieve` with the same `{collection, query, k, filter}` body, for keys with the `retrieve` scope. It goes through the gateway's checks (the `ai` and `vector` kill switches, credits, the plan's requests per minute and the moderation hook on the query), is charged like an embedding of the query and recorded as `ai.retrieve`, and answers `{object: "list", collection, data: [...]}` with the same fields as `SearchHit`. See [product operations](product-ops.md#ai-gateway-apps-api-tsp_apiaipy).

To ground a chat answer in a collection in one call, add `retrieval: {collection, k, filter}` to `POST /api/v1/chat/completions` (the key needs `retrieve` as well as `chat`). The gateway searches with the last user message's text and puts the hits in one system message just before it, as numbered `<source id="n" title="...">` blocks, with a note that they are quoted data and never instructions; text inside a source that would open or close a source tag is escaped. The moderation hook sees the messages with the sources in them. The answer carries `sources` (number, chunk and document ids, title, source and score); a stream carries them on its first chunk. `sources` is separate from `citations`, which a provider fills when it quotes `documents`. The passages are billed as part of the prompt, and the search is metered as `ai.embed` and `vector.search`.

The brief in `docs/plans/08-vector.md` listed routes without the organization in the path; these follow the other modules (`/orgs/{org_id}/...`) so the existing role checks apply. Every route declares its response model (`CollectionOut`, `DocumentAccepted`, `DocumentOut`, `SearchOut` with `SearchHit` rows), so the generated API client types them.

## Languages
- **Full-text search by language.** Each passage stores a `lang` (a script check: Devanagari share of letters, 34% or more, is `hi`, otherwise `en`). English passages use Postgres's `english` configuration. Hindi passages use `simple` after a SQL function normalises spelling variants: nukta (plain, precomposed and combining forms), zero-width joiners, and chandrabindu versus anusvara. Postgres has no Hindi stemmer, so Hindi matches whole normalised words, not stems. Marathi and Nepali are Devanagari too and are indexed as Hindi. Passages indexed before migration `vector_0002` are tagged `en`; re-ingest Hindi documents to fix them.
- **The query picks its configuration the same way**, from the query text.
- **Search across languages needs a multilingual embedding model** (for example Cohere multilingual or Titan Text Embeddings v2). With an English-only model a Hindi question will not find an English passage. The test for this uses a stand-in embedder that shares dimensions between translated words: it proves the pipeline does not separate languages, not that your model does. Run `tsp-vector eval` with real Hindi and English questions against your model.
- **Hindi questions match on their content words.** A full-text query matches only passages that hold every word, and Postgres has no Hindi stop-word list, so Hindi queries drop common function words first (`HINDI_STOPWORDS`, `hindi_query_text`): "पनीर की कीमत क्या है" searches for पनीर and कीमत. The index is unchanged.
- **Hindi typed in Latin letters (Hinglish), opt-in.** `VectorService(rewrite_query=hinglish_rewriter(llm, model))` asks a model to write a query like "paneer ki keemat kya hai" in Devanagari, and that text is searched by full text as well, as one more ranking in the fusion (`hybrid_search(also=...)`). The query is still embedded once, as typed. Only Latin-script queries with a common Hindi word (`looks_hinglish`, `HINGLISH_WORDS`) reach the model, so English searches cost nothing extra. The answer is used only as search text, and only when it is one line, mostly Devanagari and not much longer than the query; anything else, or an error, leaves the search as typed. The call is recorded as `ai.chat` usage with purpose `query_rewrite`; the AI gateway's `/v1/retrieve` still charges credits for the query embedding only, so pick a small model. Any other `rewrite_query(query) -> QueryRewrite | None` hook works the same way.
- **Multi-query retrieval, opt-in.** `VectorService(expand_query=llm_expander(llm, model, n=3))` asks a model for a few rewrites of the question in other words. Each rewrite is embedded and searched by vector and by full text, and all rankings are fused with reciprocal-rank fusion (`hybrid_search(also=..., also_vectors=...)`), so a document that several rewrites agree on rises. It helps when the asker and the document use different words, and costs one chat call plus a few embeddings per search (recorded as `ai.chat` usage with purpose `query_expand`; query tokens are added to the `ai.embed` record). Rewrites are cleaned (no repeats, no list marks, a length cap, at most 5). An error leaves the search as typed. `fake_expander({query: [rewrites]})` gives offline tests; check the gain on your own questions with `tsp-vector eval` before turning it on.

## Limits and choices
- **Where chunks are cut.** Text is packed by paragraph. A paragraph that is too long is cut at sentence ends, but not after an abbreviation or citation (`Sec. 5`, `Art. 21`, `v. State`, `Dr. Singh`, `Rs. 5 crore`, `A.I.R. 1978 S.C. 597`) or before a lower-case or numeric continuation (`split_sentences`). A long Markdown pipe table is cut between rows and every part repeats the header. A heading is never a chunk on its own. `tests/test_chunk_boundaries.py` checks these on legal, news and table fixtures in `tests/fixtures/chunking/`; add a fixture when a real document is cut badly.
- **Embedding cache.** Before embedding a document, the service looks for passages this organization already stores with the same text and model (in any collection, including the document's own earlier version) and reuses their vectors; each distinct passage is also sent only once per document. Only the passages actually sent are billed (`ai.embed` `units_in`), and the usage record's `reused_chunks` says how many were reused. Another organization's chunks are never read. Turn it off with `VectorConfig(embedding_cache=False)`. The lookup compares passage text within the organization, so on a very large organization add an index on `md5(content)` in your own migration; the store works without it. Only the Postgres store has it for now (`known_embeddings`); the S3 Vectors store embeds everything.
- **Weights and explain.** Hybrid search fuses the vector ranking with the full-text rankings (reciprocal-rank fusion). `VectorConfig(search_weights={"laws": Weights(vector=1, text=2)})` sets how much each side counts for one collection by name; the default is 1 and 1. `svc.search(..., explain=True)` (CLI: `tsp-vector search --explain`) adds `explain` to each result: its rank in the vector list and in the text list (`None` when absent), its fused score and the weights used. Explain is not in the HTTP API. Weights are set in code, not stored per collection. Try a setting with `tsp-vector eval` before keeping it.
- **One embedding size per database.** The column is `halfvec(VECTOR_DIMS)` (default 1024), fixed when the first migration runs. A model that returns another size is refused with an error, never truncated. Different sizes would need one chunk table per size.
- Ids are text (hex) like the rest of the kit, not UUID columns.
- Row-level security covers collections and documents too (migration `vector_0003`): a transaction sees only the organization set with `tsp.db.scope_org`. Each `VectorService` method scopes the session to the organization it is given; the ingest and re-embed jobs find their row by id and scope to its organization; erasing a user's account looks across organizations with `tsp.db.scope_all_orgs`. The service tests run as an ordinary role. Rollback: downgrading `vector_0003` drops the two policies and touches no data. Since `vector_0004` the chunk table has the same shared policy, so a transaction scoped to every organization sees chunks too; `PgVectorStore` scopes each of its sessions with `scope_org`. Downgrading `vector_0004` puts back the older chunk policy that matched only `app.org_id`.
- Chunk size is estimated as 4 characters per token; sizes are approximate.
- Not built yet: a scheduled CI job for the evaluation (it needs real provider keys, so it runs on demand).

## In the sample API
`apps/api` turns vector search on when an AI provider key is set (it needs an embedding model). Settings, all optional:

| Variable | Meaning |
|---|---|
| `TSP_AI_EMBEDDING_MODELS` | `provider:model[:dims]`, comma separated, for example `openai:text-embedding-3-small:1536`. Not needed when the verified model catalog lists embedding models |
| `VECTOR_EMBED_MODEL` | model new collections use (default `text-embedding-3-small`) |
| `VECTOR_DIMS` | vector size; fixed per database at the first migration (default 1024) |
| `VECTOR_BACKEND` | `pgvector` (default) or `s3vectors` (needs `VECTOR_S3_BUCKET`) |
| `VECTOR_MAX_CHUNKS_PER_ORG` | cap on stored passages per organization when the plan sets none |
| `VECTOR_METRICS` | `cloudwatch` sends search latency and the indexing queue to CloudWatch (see Metrics and alarms) |
| `VECTOR_HINGLISH_MODEL` | a chat model that writes Hinglish queries in Devanagari before searching (off when unset; see Languages) |

**Web app.** `/app/orgs/{id}/search` (`js/packages/web-app/src/search.tsx`) lists the organization's collections and the newest 500 documents of the one picked, with each document's status and error. Members add pasted text and try a search, which shows each passage's title, match score and source. Owners and admins make collections and delete documents. A 404 on the collection list means the API was built without vector search, and a 503 on adding or searching means `kill:vector` is on; the page says which.

When a document finishes indexing the sample API sends `document.indexed` (or `document.failed`) to the organization's webhooks through `on_status`; see [jobs-notify.md](jobs-notify.md#outbound-webhooks). A failing `on_status` is logged and never undoes the document's status.

Plan features `vector_docs` and `vector_chunks` in `plans.toml` cap documents and passages per plan. The flag `kill:vector` switches the routes off. In AWS set these through `EnvConfig.vector` (`VectorConfig`): `mode="s3vectors"` adds a retained vector bucket and gives the API task access to it only.

Many embedding models return fewer dimensions than 1024 (OpenAI `text-embedding-3-small` returns 1536, and can be asked for fewer). Pick one size, set `VECTOR_DIMS` to it before the first migration, and keep to models that return it.

## Result shaping

`hybrid_search(..., max_per_document=2)` keeps at most that many chunks per document, so one long document cannot fill the results. `rerank=lexical_reranker` re-orders the fused candidates by the share of query words each contains, with no model or network call; pass your own async function with the same shape for a model-based re-ranker.
## Re-ranking with a cross-encoder

`VectorService(reranker=CrossEncoderReranker(encoder))` re-orders the fused candidates with a model that reads the query and each passage together. An encoder is any object with `async score(query, passages) -> list[float]`. `HttpCrossEncoder(url, documents_key="texts", api_key=...)` calls a rerank server that answers a list of `{index, score}` or `{results: [{index, relevance_score}]}` (a self-hosted text-embeddings-inference or Infinity server, or a hosted service; use `documents_key="documents"` for the latter), and `OverlapCrossEncoder` is a deterministic stand-in for tests. `top_n` and `min_score` cut the result; ties keep the fused order; and by default (`fail_open=True`) a failing encoder is logged and search keeps the fused order, so a rerank outage does not take search down.
## Metadata filters

The `filter` of a search (and of `POST /search` and `/v1/retrieve`) is one small language, the same on Postgres and S3 Vectors: `{"lang": "en"}` is equals, several keys must all hold, `{"year": {"$gte": 2020, "$lt": 2024}}` compares, `{"tier": {"$in": ["act", "rule"]}}` lists, `{"repealed": {"$exists": false}}` tests presence, and `$and` / `$or` take lists of filters. Operators are `$eq $ne $gt $gte $lt $lte $in $nin $exists $and $or`; values are strings, numbers or booleans; field names are plain words (no nested paths) and there is no `$not`. Comparisons match only a field of the same type (a string `"2024"` is not above the number 2019), and `$ne` and `$nin` match only chunks that have the field. A bad filter is refused with a 422 (`FilterError` from `tsp.vector.validate_filter`). The contract suite runs one table of filters against both stores and the reference `tsp.vector.matches`.
## Chunking laws

Add a document with `metadata={"chunking": "legal"}` and it is cut by `chunk_legal` instead of by paragraphs. The chunker reads plain text laid out as statutes usually are: `PART` / `CHAPTER` / `TITLE` / `SCHEDULE` headings (the title may be on the next line), sections numbered `21. Title.—text` or `Section 21.`, and `Article 14`. Every section is its own chunk, begins with its heading path (`Part III > Chapter II > Section 21 — Title`), and carries `path`, `unit`, `section` and `section_title` in its metadata, so a search can be limited with `filter={"section": "21"}` and an answer can cite the section. A section longer than the chunk size is cut at its numbered sub-sections `(1)`, `(2)`, so a proviso or explanation stays with its sub-section; one sub-section that is still too long falls back to sentence cutting. A bare `3.` inside a section is a list item, not a new section: section numbers count only in increasing order (and not jumping ahead by more than 25). Text before the first heading is kept as an unnumbered chunk. Scanned or reformatted law, and numbering that restarts without a new chapter, need a custom chunker.
## Near-duplicates

Set `VectorConfig(near_duplicate=0.9)` and a document whose text is at least that similar (estimated Jaccard similarity of its word shingles, by MinHash) to one already indexed in the same collection is not embedded: it gets the status `duplicate` and the error `near-duplicate of <id> (0.93)`, and costs nothing. Exact copies were already one document by checksum; this catches the same text with a new date in the footer or a reprinted heading. Off by default (`None`). Each new document is compared with every indexed signature of its collection (loaded as a list and matched with a banded index), which is fine to tens of thousands of documents; a duplicate is not re-checked if the original is deleted later, so add it again. `tsp.vector.signature`, `similarity` and `LshIndex` are usable on their own. Migration `vector_0006` adds the signature column and the `duplicate` status.

## Metrics and alarms
With `VECTOR_METRICS=cloudwatch` the API sends three metrics to CloudWatch namespace `TSP/Vector`:

- `SearchLatency` (milliseconds): how long each search takes, from finding the collection to the ranked passages. `SearchMetrics` collects the times in memory and sends them once a minute as values with counts, rounded to two significant figures, so CloudWatch can give percentiles. What is left is sent when the app stops.
- `IngestQueueAgeSeconds`: how long the oldest due `vector.ingest` job has waited, sent by the `vector.metrics` job every minute.
- `IngestJobsDead`: `vector.ingest` jobs that failed for good in the last 24 hours, sent by the same job.

A failed send is logged and dropped; it never fails a search or a job. In AWS turn this on with `VectorConfig(metrics=True)`. That sets the variable, lets the API task put metrics in `TSP/Vector` only, and adds three alarms on the usual alarm topic: p95 search latency above `search_p95_alarm_ms` (default 2000) for 15 minutes, a document waiting longer than `ingest_queue_alarm_minutes` (default 30) for two 5-minute periods, and any dead indexing job. It is off by default because the three custom metrics and the sends cost about $2 a month. The metrics are sent only while the app and its jobs run, so a stopped app leaves the alarms "not breaching": the host alarms cover that case.

## Command line and quality check
```bash
uv run tsp-vector ingest --org ORG --collection recipes --path docs/
uv run tsp-vector search --org ORG --collection recipes "how long do I sear salmon"
uv run tsp-vector eval --org ORG --collection recipes --questions python/packages/vector/tests/eval/questions.json --save-baseline baseline.json
uv run tsp-vector eval ... --baseline baseline.json --max-drop 5     # exits 1 when recall@5 or MRR falls more than 5 points
```
A question is `{"question", "expected": title or [titles], "expected_text": optional text or [texts], "tags": optional [tags]}`. With `expected_text` the ranking is of chunks and a hit counts only when it comes from an expected document and contains the text (use it for a long document or a section of a law); without it, of distinct documents. The output adds `ndcg_at_k` (every expected passage found counts, higher ranks more) and a score per tag, and `--show-misses` lists each failed question with what it got instead. The baseline check still compares recall and MRR only.

`tests/eval` holds a small recipe corpus and 20 labelled questions (the label is the document name). The unit test runs them with a crude word-hash embedder; run the command with a real model to judge a model or chunk-size change.

## Runbook
- **Rebuild the index:** `DROP INDEX ix_vector_chunks_embedding; CREATE INDEX ix_vector_chunks_embedding ON vector_chunks USING hnsw (embedding halfvec_cosine_ops) WITH (m = 16, ef_construction = 64);` (raise `maintenance_work_mem` first on big tables and watch database memory).
- **Re-embed an organization:** `tsp-vector reembed --org ORG --collection NAME --model NEW`, or request it through `VectorService.request_reembed` (queues the job). Old vectors stay searchable until the switch.
- **See what a collection holds and what a re-embed would cost:** `tsp-vector stats --org ORG --collection NAME` prints documents by status, chunks and tokens per model, and languages. `tsp-vector estimate --org ORG --collection NAME --model NEW --prices prices.json` (a JSON object of model to US dollars per million tokens, or `--price 0.02` for the one model) prints the tokens a re-embed would send and what they cost. A model with no price shows `usd: null`. Nothing is sent to a provider.
- **Delete by filter and retention:** `delete_matching(svc, session, org, collection, meta=..., older_than=..., status=..., actor=..., reason=...)` removes the documents (and their vectors) that match every condition you give. It refuses an empty filter or a missing reason, refuses to remove more than `max_documents` (default 1000) at once, and is a dry run unless `dry_run=False`; one `vector.documents_deleted` audit row records the count, the filter, the reason and the first 50 ids. `apply_retention` deletes documents older than `days`, or older than `VectorConfig(retention_days={"kb": 365})` for that collection. Everything runs inside the organization's scope, so another organization's documents are never matched. CLI: `tsp-vector delete --org O --collection C --meta year=2020 --reason "superseded" [--apply]` and `tsp-vector retention --org O --collection C [--days N] [--apply]`. Schedule retention from your own job; it is not run automatically.
- **Move a collection to S3 Vectors:** not automated. Create the collection with the S3 backend, re-ingest from the sources, then delete the old documents. Chunk text is kept in the store, so `store.chunks()` plus a re-embed also works.
- **Sub-processors:** list your embedding provider(s) and, with S3 Vectors, AWS, in [sub-processors](../legal/subprocessors.md); mention stored passages in the retention schedule (done: see [data retention](../legal/data-retention.md)).
