"""Where a link came from: the source document, the extractor and version that produced it, and
how sure it was. Stored in the link's ``attrs["provenance"]``, so no schema change is needed."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from tsp.db import rescope_org

from .types import Edge

KEY = "provenance"


@dataclass(frozen=True)
class Provenance:
    source_document_id: uuid.UUID | None = None
    extractor: str | None = None  # name and version, e.g. "legal-ner 1.4"
    confidence: float | None = None  # 0.0 to 1.0

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.source_document_id is not None:
            out["source_document_id"] = str(self.source_document_id)
        if self.extractor:
            out["extractor"] = self.extractor
        if self.confidence is not None:
            out["confidence"] = self.confidence
        return out

    def validate(self) -> None:
        if self.confidence is not None and not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence must be between 0 and 1")

    @property
    def complete(self) -> bool:
        return None not in (self.source_document_id, self.extractor, self.confidence) and bool(
            self.extractor
        )


def read(attrs: Mapping[str, Any] | None) -> Provenance | None:
    """The provenance recorded on a link or edge, or ``None`` when it has none."""
    raw = (attrs or {}).get(KEY)
    if not isinstance(raw, dict):
        return None
    doc = raw.get("source_document_id")
    conf = raw.get("confidence")
    return Provenance(
        uuid.UUID(doc) if doc else None,
        raw.get("extractor"),
        float(conf) if conf is not None else None,
    )


async def low_confidence_links(
    g: Any,
    org_id: str,
    below: float = 0.6,
    *,
    rel: str | None = None,
    include_unrated: bool = False,
    limit: int = 100,
) -> list[Edge]:
    """Links whose recorded confidence is under ``below``, least sure first, for review. With
    ``include_unrated`` links that carry no confidence at all are listed too, after the rated ones."""
    from .service import _EDGE_COLS, _edge

    await rescope_org(g.s, org_id)
    rows = await g.s.execute(
        text(
            f"""
            SELECT {_EDGE_COLS}
            FROM g_links l
            WHERE l.org_id = :org AND (CAST(:rel AS text) IS NULL OR l.rel = :rel)
              AND (
                (l.attrs -> 'provenance' ->> 'confidence') IS NOT NULL
                  AND CAST(l.attrs -> 'provenance' ->> 'confidence' AS float) < :below
                OR (:unrated AND (l.attrs -> 'provenance' ->> 'confidence') IS NULL)
              )
            ORDER BY CAST(l.attrs -> 'provenance' ->> 'confidence' AS float) NULLS LAST,
                     l.created_at, l.id
            LIMIT :limit
            """
        ),
        {"org": org_id, "rel": rel, "below": below, "unrated": include_unrated, "limit": limit},
    )
    return [_edge(r, 0) for r in rows]
