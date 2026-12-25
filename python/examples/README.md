# Examples

Small scripts and apps that run without a database, an API key or the network. Each one has a test (`packages/vector/tests/test_examples_run.py` for now) so it cannot rot.

```bash
cd python
uv run python examples/vector_chunk_and_fuse.py
```

| Script | Shows |
|---|---|
| `vector_chunk_and_fuse.py` | Splitting a Markdown document into chunks under their headings, Hindi query clean-up, and fusing a vector ranking with a keyword ranking |
| `quickstart/app.py` | A product API in under 100 lines: roles from `tsp-accounts`, plans and a GST quote from `tsp-payments`, an answer from `tsp-ai` behind a stand-in model. Test: `examples/tests/test_quickstart_app.py` |
| `content_site/flow.py` | A story from graph entity to pipeline run, CMS draft, review and publish, then a paywall decision for a new reader, with a stand-in model. Needs an empty Postgres database (`DATABASE_URL`). Test: `examples/tests/test_content_site_flow.py` (skips without Postgres) |
| `rag_chat/chat.py` | Index a few help pages with `tsp-vector`, search them, and ground a chat reply in the passages found, with stand-in embedding and chat models. Needs Postgres with pgvector (`docker compose up -d postgres`). Test: `examples/tests/test_rag_chat.py` (skips without Postgres) |
