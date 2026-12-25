from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from typing import Any, cast

from .config import Weights
from .lang import detect_lang
from .store import Hit

RRF_K = 60
Reranker = Callable[[str, list[Hit]], Awaitable[list[Hit]]]


def rrf(
    rankings: list[list[Hit]],
    k: int = RRF_K,
    *,
    weights: Sequence[float] | None = None,
    ranks: dict[str, list[int | None]] | None = None,
) -> list[Hit]:
    """Reciprocal-rank fusion: a hit's score is the sum of ``weight / (k + rank)`` over the lists it
    appears in (weight 1 by default). ``ranks``, when given, is filled with each hit's 1-based
    rank in every list (``None`` where it is absent)."""
    scores: dict[str, float] = {}
    first: dict[str, Hit] = {}
    for n, ranking in enumerate(rankings):
        w = 1.0 if weights is None else weights[n]
        for rank, hit in enumerate(ranking, start=1):
            scores[hit["id"]] = scores.get(hit["id"], 0.0) + w / (k + rank)
            first.setdefault(hit["id"], hit)
            if ranks is not None:
                ranks.setdefault(hit["id"], [None] * len(rankings))[n] = rank
    return [
        {**first[i], "score": s} for i, s in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    ]


async def hybrid_search(
    store: Any,
    org_id: str,
    collection_id: str,
    query: str,
    vector: list[float],
    *,
    k: int = 10,
    filter: dict[str, Any] | None = None,
    model: str | None = None,
    candidates: int = 4,
    rerank: Reranker | None = None,
    also: Sequence[str] = (),
    weights: Weights | None = None,
    explain: bool = False,
) -> list[Hit]:
    """Vector top ``k*candidates`` plus full-text top ``k*candidates`` (when the store has full-text
    search), fused with RRF, optionally re-ranked, cut to ``k``. ``also``: more texts to search by
    full text, each its own ranking in the fusion (e.g. the query rewritten in Devanagari)."""
    n = k * candidates
    rankings = [await store.query(org_id, collection_id, vector, n, filter, model)]
    if hasattr(store, "text_query"):
        for q in [query, *also]:
            if q.strip():
                rankings.append(
                    await store.text_query(
                        org_id, collection_id, q, n, filter, model, detect_lang(q)
                    )
                )
    w = weights or Weights()
    kinds = ["vector"] + ["text"] * (len(rankings) - 1)
    ranks: dict[str, list[int | None]] = {}
    hits = rrf(
        rankings,
        weights=[w.vector if kind == "vector" else w.text for kind in kinds],
        ranks=ranks,
    )[: max(k, n // 2) if rerank else k]
    if explain:
        for hit in hits:
            r = ranks[hit["id"]]
            cast(dict[str, Any], hit)["explain"] = {
                "vector_rank": r[0],
                "text_rank": next((x for x in r[1:] if x is not None), None),
                "score": hit["score"],
                "weights": {"vector": w.vector, "text": w.text},
            }
    if rerank:
        hits = (await rerank(query, hits))[:k]
    return hits
