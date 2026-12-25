"""Find entities that may be the same thing, for a person to review. Nothing is merged here."""

from __future__ import annotations

import csv
import io
import uuid
from dataclasses import dataclass

from sqlalchemy import select, text
from tsp.db import rescope_org

from .models import Entity
from .service import GraphService

CSV_COLUMNS = ["kind", "score", "reason", "a_id", "a_name", "b_id", "b_name"]


@dataclass(frozen=True)
class DuplicateCandidate:
    a: Entity
    b: Entity
    score: float  # 1.0 for an exact shared name or id, else the best trigram similarity
    reason: str  # "external id", "shared alias" or "similar names"
    matched: tuple[str, str]  # the two names that matched


def _conflict(a: Entity, b: Entity) -> bool:
    """Entities that hold different values for one external id are different things."""
    return any(k in b.external_ids and b.external_ids[k] != v for k, v in a.external_ids.items())


def _shared_id(a: Entity, b: Entity) -> tuple[str, str] | None:
    for k, v in a.external_ids.items():
        if v not in (None, "") and b.external_ids.get(k) == v:
            return k, str(v)
    return None


async def duplicate_candidates(
    g: GraphService,
    org_id: str,
    kind: str | None = None,
    *,
    min_score: float = 0.6,
    limit: int = 100,
) -> list[DuplicateCandidate]:
    """Pairs of entities of one kind whose names or ids suggest they are the same thing, best first.

    Pairs that disagree on an external id are left out (they are namesakes). A pair is listed
    once, with its strongest reason. The result is a review list: merge by hand."""
    if not 0.3 <= min_score <= 1.0:
        raise ValueError("min_score must be between 0.3 and 1.0")
    await rescope_org(g.s, org_id)
    rows = await g.s.execute(
        text(
            """
            SELECT a.entity_id AS x, b.entity_id AS y, a.alias AS xa, b.alias AS yb,
                   similarity(a.normalised, b.normalised) AS sim, (a.normalised = b.normalised) AS same
            FROM g_aliases a
            JOIN g_aliases b ON b.org_id = a.org_id AND a.entity_id < b.entity_id
                 AND (a.normalised = b.normalised OR (a.normalised % b.normalised
                      AND similarity(a.normalised, b.normalised) >= :min))
            JOIN g_entities ea ON ea.id = a.entity_id
            JOIN g_entities eb ON eb.id = b.entity_id AND eb.kind = ea.kind
            WHERE a.org_id = :org AND (CAST(:kind AS text) IS NULL OR ea.kind = :kind)
            ORDER BY sim DESC, x, y
            LIMIT :cap
            """
        ),
        {"org": org_id, "kind": kind, "min": min_score, "cap": limit * 20},
    )
    pairs: dict[tuple[uuid.UUID, uuid.UUID], tuple[float, str, tuple[str, str]]] = {}
    for r in rows:
        score = 1.0 if r.same else float(r.sim)
        reason = "shared alias" if r.same else "similar names"
        key = (r.x, r.y)
        if key not in pairs or score > pairs[key][0]:
            pairs[key] = (score, reason, (r.xa, r.yb))
    q = select(Entity).where(Entity.org_id == org_id)
    if kind:
        q = q.where(Entity.kind == kind)
    by_id = {e.id: e for e in (await g.s.execute(q)).scalars()}
    # entities that share an external id, whatever their names
    seen: dict[tuple[str, str, str], uuid.UUID] = {}
    for e in sorted(by_id.values(), key=lambda e: str(e.id)):
        for k, v in e.external_ids.items():
            if v in (None, ""):
                continue
            tag = (e.kind, k, str(v))
            first = seen.setdefault(tag, e.id)
            if first != e.id:
                key = (first, e.id) if str(first) < str(e.id) else (e.id, first)
                pairs[key] = (1.0, "external id", (f"{k}={v}", f"{k}={v}"))
    out: list[DuplicateCandidate] = []
    for (x, y), (score, reason, matched) in pairs.items():
        a, b = by_id.get(x), by_id.get(y)
        if a is None or b is None or a.kind != b.kind:
            continue
        if reason != "external id" and _conflict(a, b):
            continue
        if reason == "external id" and _shared_id(a, b) is None:
            continue
        out.append(DuplicateCandidate(a, b, round(score, 4), reason, matched))
    out.sort(key=lambda c: (-c.score, str(c.a.id), str(c.b.id)))
    return out[:limit]


def to_csv(candidates: list[DuplicateCandidate]) -> str:
    """One row per pair, for a reviewer's spreadsheet."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(CSV_COLUMNS)
    for c in candidates:
        w.writerow([c.a.kind, f"{c.score:.2f}", c.reason, c.a.id, c.a.name, c.b.id, c.b.name])
    return buf.getvalue()
