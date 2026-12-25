# Limits and defaults

The numbers a module uses when you configure nothing, so you do not have to read the code to find them. A test (`python/examples/tests/test_limits_page.py`) reads each default from the code and fails when this page says something else. Settings read from the environment are in [settings](settings.md).

| Module | Limit | Default | Change it with |
|---|---|---|---|
| `tsp.vector` | Passage size | 400 tokens (estimated at 4 characters each) | `VectorConfig(chunk_tokens=...)` |
| `tsp.vector` | Passage overlap | 60 tokens | `VectorConfig(chunk_overlap=...)` |
| `tsp.vector` | Passages embedded per call | 96 | `VectorConfig(embed_batch=...)` |
| `tsp.vector` | Search candidates per ranking | `k` × 4 | `VectorConfig(candidates=...)` |
| `tsp.vector` | Largest document | 20 MiB | `VectorConfig(max_document_bytes=...)` |
| `tsp.vector` | Embedding size | 1024 | `VECTOR_DIMS`, fixed at the first migration |
| `tsp.jobs` | Jobs run at once per worker | 4 | `Worker(concurrency=...)` |
| `tsp.jobs` | Wait between polls | 2 seconds | `Worker(poll_interval=...)` |
| `tsp.jobs` | Lease before a crashed job is taken again | 10 minutes | `Worker(lease=...)` |
| `tsp.paywall` | Readers on one network before it counts as shared | 3 different meters a day | `Paywall(shared_after=...)` |
| `tsp.paywall` | Gift link uses | 3 | `create_gift(max_uses=...)` |
| `tsp.paywall` | Gift link lifetime | 7 days | `create_gift(days=...)` |
| `tsp.paywall` | Gift links per reader per day | 10 | `create_gift(limit_per_day=...)` |
| Sample API | Request body | 1 MiB | `TSP_MAX_BODY_BYTES` |

Plan features such as seats, vector documents and passages, and crawl pages are set per plan in `plans.toml` ([payments](modules/payments.md)).

## Glossary

- **Organization (org)**: the customer account that owns data. Every tenant table has an `org_id`.
- **Row-level security (RLS)**: a Postgres policy that shows a transaction only the rows of the organization set with `scope_org`. It binds ordinary roles, not superusers.
- **`tsp_app`**: the ordinary database role the deployed API connects as, so RLS binds.
- **Module / package**: one `tsp-<name>` package under the shared `tsp` namespace.
- **Connector, strategy**: a connector names a source and its streams; its strategies are the ways to fetch them, tried in order.
- **Cursor**: where a source stream resumed last; it moves only when a batch commits.
- **Workflow, step, checkpoint**: a graph of steps run as jobs; each step's output is stored so a crash repeats only the unfinished step.
- **Entity, claim, link**: the knowledge graph's nodes (people, places, laws), statements about them, and typed edges between them, with dates when each held.
- **Meter**: the paywall's count of free stories a reader has opened; it is kept in a cookie and checked against the network and browser.
- **Gift link**: a signed link that lets one reader open one story past the paywall.
- **Entitlements**: what a plan allows (features and credits), read from `plans.toml`.
- **Credits**: a prepaid balance in a ledger; AI calls and some features spend it.
- **Paise**: one hundredth of a rupee. All money is whole paise, never floats.
- **GST, GSTIN, intra- and inter-state**: Indian sales tax; its 15-character tax id; CGST and SGST split an in-state sale and IGST taxes a sale across states.
- **RRF (reciprocal-rank fusion)**: how vector and keyword rankings are merged: each hit scores the sum of 1/(60 + rank) over the lists it is in.
- **RAG**: answering from retrieved passages: search first, then give the passages to the model.
- **hreflang**: the page markup that says which URL holds which language of a page.
- **Kill switch**: a flag named `kill:<module>` that turns a module's routes off.
