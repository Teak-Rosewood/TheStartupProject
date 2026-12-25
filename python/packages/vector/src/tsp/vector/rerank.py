"""Re-ranking with a cross-encoder: a model that reads the query and each passage together.

``VectorService(reranker=CrossEncoderReranker(encoder))`` re-orders the fused candidates from
``hybrid_search``. The encoder is any object with ``score``; ``HttpCrossEncoder`` talks to a rerank
server that speaks the common ``/rerank`` shape (a self-hosted Hugging Face text-embeddings-inference
or Infinity server, or a hosted service), and ``OverlapCrossEncoder`` is a deterministic stand-in
for tests and local runs.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from typing import Any, Protocol

import httpx

from .store import Hit

log = logging.getLogger(__name__)
_WORD = re.compile(r"\w+", re.UNICODE)


class RerankError(RuntimeError):
    """The encoder failed or answered with the wrong number of scores."""


class CrossEncoder(Protocol):
    async def score(self, query: str, passages: Sequence[str]) -> list[float]:
        """One relevance score per passage, in the same order; higher is more relevant."""
        ...


class OverlapCrossEncoder:
    """Scores a passage by the share of distinct query words it contains. No model, no network."""

    async def score(self, query: str, passages: Sequence[str]) -> list[float]:
        words = {w.lower() for w in _WORD.findall(query)}
        if not words:
            return [0.0] * len(passages)
        return [len(words & {w.lower() for w in _WORD.findall(p)}) / len(words) for p in passages]


class HttpCrossEncoder:
    """Calls ``POST <url>`` with ``{"query", "texts"|"documents"}`` and reads back either a list of
    ``{"index", "score"|"relevance_score"}`` objects or a ``{"results": [...]}`` wrapper.

    ``documents_key`` picks the request field (``texts`` for text-embeddings-inference, ``documents``
    for most hosted services). Pass ``client`` to share a connection pool or to inject a transport.
    """

    def __init__(
        self,
        url: str,
        *,
        model: str | None = None,
        api_key: str | None = None,
        documents_key: str = "texts",
        timeout: float = 10.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.url, self.model, self.documents_key = url, model, documents_key
        self._headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._client = client or httpx.AsyncClient(timeout=timeout)

    async def score(self, query: str, passages: Sequence[str]) -> list[float]:
        body: dict[str, Any] = {"query": query, self.documents_key: list(passages)}
        if self.model:
            body["model"] = self.model
        try:
            resp = await self._client.post(self.url, json=body, headers=self._headers)
            resp.raise_for_status()
            data = resp.json()
        except (httpx.HTTPError, ValueError) as e:
            raise RerankError(f"rerank request failed: {e}") from e
        items = data.get("results", data.get("data")) if isinstance(data, dict) else data
        if not isinstance(items, list):
            raise RerankError("rerank answer has no result list")
        scores: list[float | None] = [None] * len(passages)
        for item in items:
            try:
                i = int(item["index"])
                scores[i] = float(item.get("relevance_score", item.get("score")))
            except (KeyError, TypeError, ValueError, IndexError) as e:
                raise RerankError(f"unreadable rerank result {item!r}") from e
        if any(s is None for s in scores):
            raise RerankError("rerank answer is missing scores")
        return [float(s) for s in scores if s is not None]


class CrossEncoderReranker:
    """A ``Reranker`` for ``hybrid_search``: score every candidate, sort by score, keep ``top_n``.

    Ties keep the fused order. Hits scoring below ``min_score`` are dropped. With ``fail_open`` (the
    default) an encoder failure logs a warning and returns the candidates as they came, so search
    still answers; set it to False to see the error instead.
    """

    def __init__(
        self,
        encoder: CrossEncoder,
        *,
        top_n: int | None = None,
        min_score: float | None = None,
        fail_open: bool = True,
    ) -> None:
        self.encoder, self.top_n, self.min_score, self.fail_open = (
            encoder,
            top_n,
            min_score,
            fail_open,
        )

    async def __call__(self, query: str, hits: list[Hit]) -> list[Hit]:
        if not hits:
            return hits
        try:
            scores = await self.encoder.score(query, [h["content"] for h in hits])
            if len(scores) != len(hits):
                raise RerankError(f"{len(scores)} scores for {len(hits)} passages")
        except Exception as e:
            if not self.fail_open:
                raise
            log.warning("rerank failed, keeping the fused order: %s", e)
            return hits
        ranked = sorted(
            zip(scores, range(len(hits)), hits, strict=True), key=lambda t: (-t[0], t[1])
        )
        out: list[Hit] = [
            {**h, "score": s} for s, _, h in ranked if self.min_score is None or s >= self.min_score
        ]
        return out[: self.top_n] if self.top_n is not None else out
