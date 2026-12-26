from __future__ import annotations

import pytest
from tsp.vector import cap_per_document, hybrid_search, lexical_reranker
from tsp.vector.store import Hit


def hit(i: str, doc: str, text: str = "") -> Hit:
    return {"id": i, "document_id": doc, "score": 0.0, "content": text, "metadata": {}}


class FakeStore:
    def __init__(self, hits: list[Hit]) -> None:
        self.hits = hits

    async def query(self, *args: object) -> list[Hit]:
        return self.hits


def test_cap_per_document_keeps_order_and_limit() -> None:
    hits = [hit("a", "d1"), hit("b", "d1"), hit("c", "d2"), hit("d", "d1"), hit("e", "d2")]
    assert [h["id"] for h in cap_per_document(hits, 2)] == ["a", "b", "c", "e"]


def test_cap_per_document_rejects_zero() -> None:
    with pytest.raises(ValueError):
        cap_per_document([], 0)


async def test_lexical_reranker_orders_by_query_coverage() -> None:
    hits = [hit("a", "d", "refund policy"), hit("b", "d", "refund policy for annual plans")]
    out = await lexical_reranker("annual plan refund policy", hits)
    assert out[0]["id"] == "b"
    assert out[0]["score"] > out[1]["score"]


async def test_lexical_reranker_ties_keep_order_and_empty_query() -> None:
    hits = [hit("a", "d", "x"), hit("b", "d", "y")]
    assert [h["id"] for h in await lexical_reranker("zzz", hits)] == ["a", "b"]
    assert await lexical_reranker("  ", hits) == hits


async def test_hybrid_search_caps_documents_and_reranks() -> None:
    store = FakeStore(
        [hit(f"c{i}", "d1", "alpha") for i in range(3)] + [hit("z", "d2", "alpha beta")]
    )
    out = await hybrid_search(
        store, "o", "c", "alpha beta", [0.0], k=3, max_per_document=1, rerank=lexical_reranker
    )
    assert [h["id"] for h in out] == ["z", "c0"]
