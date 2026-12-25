"""Collection statistics and a cost estimate for re-embedding with another model."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.db import rescope_org


@dataclass
class CollectionStats:
    collection: str
    embed_model: str
    dims: int
    documents: dict[str, int] = field(default_factory=dict)  # by status
    chunks: int = 0  # chunks written by the collection's current model
    tokens: int = 0  # tokens in those chunks: what a re-embed has to send
    models: dict[str, int] = field(default_factory=dict)  # chunks per embedding model
    languages: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "collection": self.collection,
            "embed_model": self.embed_model,
            "dims": self.dims,
            "documents": self.documents,
            "chunks": self.chunks,
            "tokens": self.tokens,
            "models": self.models,
            "languages": self.languages,
        }


@dataclass(frozen=True)
class ReembedEstimate:
    model: str
    chunks: int
    tokens: int
    usd: float | None  # None when no price is known for the model
    price_per_million: float | None


async def collection_stats(
    session: AsyncSession, org_id: str, collection_id: str
) -> CollectionStats:
    await rescope_org(session, org_id)
    col = (
        await session.execute(
            text(
                "SELECT name, embed_model, dims FROM vector_collections WHERE id = :c AND org_id = :o"
            ),
            {"c": collection_id, "o": org_id},
        )
    ).first()
    if col is None:
        raise LookupError("no such collection")
    out = CollectionStats(col.name, col.embed_model, col.dims)
    args = {"c": collection_id, "o": org_id}
    for r in await session.execute(
        text(
            "SELECT status, count(*) n FROM vector_documents "
            "WHERE collection_id = :c AND org_id = :o GROUP BY status"
        ),
        args,
    ):
        out.documents[r.status] = r.n
    for r in await session.execute(
        text(
            "SELECT embed_model, count(*) n, coalesce(sum(token_count), 0) toks FROM vector_chunks "
            "WHERE collection_id = :c AND org_id = :o GROUP BY embed_model"
        ),
        args,
    ):
        out.models[r.embed_model] = r.n
        if r.embed_model == col.embed_model:
            out.chunks, out.tokens = r.n, int(r.toks)
    for r in await session.execute(
        text(
            "SELECT lang, count(*) n FROM vector_chunks "
            "WHERE collection_id = :c AND org_id = :o AND embed_model = :m GROUP BY lang"
        ),
        {**args, "m": col.embed_model},
    ):
        out.languages[r.lang or "und"] = r.n
    return out


def load_prices(path: str | Path) -> dict[str, float]:
    """A JSON object of model name to US dollars per million input tokens."""
    raw = json.loads(Path(path).read_text())
    if not isinstance(raw, dict):
        raise ValueError("prices file must be a JSON object of model to dollars per million tokens")
    return {str(k): float(v) for k, v in raw.items()}


def estimate_reembed(
    stats: CollectionStats, model: str, prices: dict[str, float] | None = None
) -> ReembedEstimate:
    """Tokens and dollars to embed every chunk again with ``model``. Chunks are not re-cut."""
    price = (prices or {}).get(model)
    usd = None if price is None else round(stats.tokens / 1_000_000 * price, 6)
    return ReembedEstimate(model, stats.chunks, stats.tokens, usd, price)
