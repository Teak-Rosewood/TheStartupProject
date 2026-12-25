from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from .lang import detect_lang
from .store import Hit

RRF_K = 60
Reranker = Callable[[str, list[Hit]], Awaitable[list[Hit]]]


def rrf(rankings: list[list[Hit]], k: int = RRF_K) -> list[Hit]:
    """Reciprocal-rank fusion: a hit's score is the sum of 1/(k+rank) over the lists it appears in."""
    scores: dict[str, float] = {}
    first: dict[str, Hit] = {}
    for ranking in rankings:
        for rank, hit in enumerate(ranking, start=1):
            scores[hit["id"]] = scores.get(hit["id"], 0.0) + 1.0 / (k + rank)
            first.setdefault(hit["id"], hit)
    return [
        {**first[i], "score": s} for i, s in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    ]


_WORD = re.compile(r"\w+", re.UNICODE)


def cap_per_document(hits: list[Hit], max_per_document: int) -> list[Hit]:
    """Keep at most ``max_per_document`` hits from each document, in the original order, so one long
    document cannot fill the whole result."""
    if max_per_document < 1:
        raise ValueError("max_per_document must be at least 1")
    seen: dict[str, int] = {}
    out: list[Hit] = []
    for hit in hits:
        n = seen.get(hit["document_id"], 0)
        if n < max_per_document:
            seen[hit["document_id"]] = n + 1
            out.append(hit)
    return out


async def lexical_reranker(query: str, hits: list[Hit]) -> list[Hit]:
    """A free re-ranker: orders hits by the share of distinct query words they contain, keeping the
    fused order for ties. Needs no model or network; plug in as ``rerank=lexical_reranker``."""
    words = {w.lower() for w in _WORD.findall(query)}
    if not words:
        return hits

    def cover(hit: Hit) -> float:
        found = {w.lower() for w in _WORD.findall(hit["content"])}
        return len(words & found) / len(words)

    scored = [(cover(h), i, h) for i, h in enumerate(hits)]
    scored.sort(key=lambda t: (-t[0], t[1]))
    return [{**h, "score": c} for c, _, h in scored]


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
    max_per_document: int | None = None,
    also_vectors: Sequence[list[float]] = (),
) -> list[Hit]:
    """Vector top ``k*candidates`` plus full-text top ``k*candidates`` (when the store has full-text
    search), fused with RRF, optionally re-ranked, cut to ``k``. ``also``: more texts to search by
    full text, each its own ranking in the fusion (e.g. the query rewritten in Devanagari).
    ``also_vectors``: embeddings of rewritten queries, each searched by vector and fused the same way.
    ``max_per_document``: keep at most that many hits per document."""
    n = k * candidates
    rankings = [await store.query(org_id, collection_id, vector, n, filter, model)]
    for v in also_vectors:
        rankings.append(await store.query(org_id, collection_id, v, n, filter, model))
    if hasattr(store, "text_query"):
        for q in [query, *also]:
            if q.strip():
                rankings.append(
                    await store.text_query(
                        org_id, collection_id, q, n, filter, model, detect_lang(q)
                    )
                )
    fused = rrf(rankings)
    if max_per_document is not None:
        fused = cap_per_document(fused, max_per_document)
    hits = fused[: max(k, n // 2) if rerank else k]
    if rerank:
        hits = (await rerank(query, hits))[:k]
    return hits
