import json

import pytest
from test_vector_service import DOC, ORG, as_app_role, indexed  # noqa: F401
from tsp.vector.cli import main
from tsp.vector.stats import collection_stats, estimate_reembed, load_prices


async def test_stats_count_documents_chunks_and_tokens(db, embedder):
    svc, _ = await indexed(db, embedder)
    async with db.session() as s:
        col = await svc.collection(s, ORG, "kb")
        st = await collection_stats(s, ORG, col.id)
    assert st.documents == {"ready": 1}
    assert st.chunks >= 1 and st.tokens > 0
    assert st.models == {"m1": st.chunks}
    assert sum(st.languages.values()) == st.chunks


async def test_stats_ignore_other_orgs(db, embedder):
    svc, _ = await indexed(db, embedder)
    async with db.session() as s:
        col = await svc.collection(s, ORG, "kb")
        with pytest.raises(LookupError):
            await collection_stats(s, "other", col.id)


async def test_estimate_prices_the_tokens_and_reports_a_missing_price(db, embedder):
    svc, _ = await indexed(db, embedder)
    async with db.session() as s:
        col = await svc.collection(s, ORG, "kb")
        st = await collection_stats(s, ORG, col.id)
    est = estimate_reembed(st, "m2", {"m2": 2.0})
    assert est.tokens == st.tokens and est.usd == round(st.tokens * 2.0 / 1e6, 6)
    unknown = estimate_reembed(st, "m3", {"m2": 2.0})
    assert unknown.usd is None and unknown.price_per_million is None


def test_load_prices(tmp_path):
    f = tmp_path / "p.json"
    f.write_text(json.dumps({"a": 0.02, "b": "1"}))
    assert load_prices(f) == {"a": 0.02, "b": 1.0}
    f.write_text("[1]")
    with pytest.raises(ValueError):
        load_prices(f)


def test_cli_registers_stats_and_estimate(capsys):
    with pytest.raises(SystemExit) as e:
        main(["estimate", "--org", "o", "--collection", "c"])  # --model is required
    assert e.value.code == 2
