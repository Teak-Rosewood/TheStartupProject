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
