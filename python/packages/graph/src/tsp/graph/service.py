from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from typing import Any, Literal

from sqlalchemy import and_, delete, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.db import rescope_org

from .models import Alias, Claim, Document, Entity, Link, Stance
from .resolve import normalise, romanise


from .provenance import KEY as PROVENANCE_KEY
from .provenance import Provenance
from .resolve import normalise
from .types import Candidate, Edge, Node, Path, as_node

AliasInput = str | tuple[str, str | None]  # "text" or ("text", "lang")
ALIAS_CSV_COLUMNS = ("kind", "name", "alias", "lang")
SUPERSEDES = "supersedes"  # a link from a newer document to the one it replaces
_MAX_VERSIONS = 200  # how far a chain of versions is followed
_VALID = (
    "(CAST(:at AS date) IS NULL OR ((l.valid_from IS NULL OR l.valid_from <= CAST(:at AS date)) "
    "AND (l.valid_to IS NULL OR CAST(:at AS date) < l.valid_to)))"
)
_RELS = "(CAST(:rels AS text[]) IS NULL OR l.rel = ANY(CAST(:rels AS text[])))"
_EDGE_COLS = (
    "l.id, l.src_kind, l.src_id, l.rel, l.dst_kind, l.dst_id, l.valid_from, l.valid_to, "
    "l.attrs, l.evidence_claim_id"
)


def _edge(row: Any, depth: int = 1) -> Edge:
    return Edge(
        id=row.id,
        src=(row.src_kind, row.src_id),
        rel=row.rel,
        dst=(row.dst_kind, row.dst_id),
        valid_from=row.valid_from,
        valid_to=row.valid_to,
        depth=depth,
        attrs=row.attrs,
        evidence_claim_id=row.evidence_claim_id,
    )


def _key(n: Node) -> str:
    return f"{n[0]}:{n[1]}"


def _parse_key(k: str) -> Node:
    kind, _, id_ = k.partition(":")
    return kind, uuid.UUID(id_)


class GraphService:
    """Entities, claims, links, stances and queries for one session. Every call names its ``org_id``.

    ``exclusive`` opts relations into "latest wins": ``{"holds_role": "dst"}`` means a role has one
    holder at a time, so linking a new holder from a date closes the previous holder's link on that
    date; ``{"member_of": "src"}`` means an entity belongs to one group at a time.
    """

    def __init__(
        self,
        session: AsyncSession,
        exclusive: Mapping[str, Literal["src", "dst"]] | None = None,
        require_provenance: bool = False,
    ):
        self.s = session
        self.exclusive = dict(exclusive or {})
        self.require_provenance = (
            require_provenance  # link() then needs source, extractor, confidence
        )

    # -- entities ------------------------------------------------------------------------------

    async def upsert_entity(
        self,
        org_id: str,
        kind: str,
        name: str,
        aliases: Iterable[AliasInput] = (),
        attrs: Mapping[str, Any] | None = None,
        external_ids: Mapping[str, Any] | None = None,
        lang: str | None = None,
    ) -> Entity:
        """Find the entity by external id, else by an alias equal to ``name``, else create it.

        An entity of the same name that holds a different value for one of ``external_ids`` is a
        namesake, not a match. Attributes and external ids are merged into an existing entity;
        aliases are added.
        """
        await rescope_org(self.s, org_id)
        entity = await self._find_entity(org_id, kind, name, external_ids or {})
        if entity is None:
            entity = Entity(
                org_id=org_id,
                kind=kind,
                name=name,
                attrs=dict(attrs or {}),
                external_ids=dict(external_ids or {}),
            )
            self.s.add(entity)
            await self.s.flush()
        else:
            entity.attrs = {**entity.attrs, **(attrs or {})}
            entity.external_ids = {**entity.external_ids, **(external_ids or {})}
        await self.add_aliases(org_id, entity.id, [(name, lang), *aliases])
        await self.s.flush()
        return entity

    async def _find_entity(
        self, org_id: str, kind: str, name: str, external_ids: Mapping[str, Any]
    ) -> Entity | None:
        for k, v in external_ids.items():
            found = (
                await self.s.execute(
                    select(Entity)
                    .where(Entity.org_id == org_id, Entity.kind == kind)
                    .where(Entity.external_ids.contains({k: v}))
                    .limit(1)
                )
            ).scalar_one_or_none()
            if found:
                return found
        named = await self.s.execute(
            select(Entity)
            .join(Alias, Alias.entity_id == Entity.id)
            .where(Entity.org_id == org_id, Entity.kind == kind)
            .where(Alias.normalised == normalise(name))
            .order_by(Entity.created_at)
        )
        for candidate in named.scalars():
            if all(candidate.external_ids.get(k, v) == v for k, v in external_ids.items()):
                return candidate
        return None

    async def add_aliases(
        self, org_id: str, entity_id: uuid.UUID, aliases: Iterable[AliasInput]
    ) -> None:
        await rescope_org(self.s, org_id)
        rows: dict[str, dict[str, Any]] = {}
        for a in aliases:
            alias, lang = (a, None) if isinstance(a, str) else a
            for text_, lang_ in ((alias, lang), (romanise(alias), "und-Latn")):
                norm = normalise(text_)
                if norm and norm not in rows:
                    rows[norm] = {
                        "org_id": org_id,
                        "entity_id": entity_id,
                        "alias": text_,
                        "lang": lang_,
                        "normalised": norm,
                    }
        if rows:
            await self.s.execute(
                insert(Alias)
                .values(list(rows.values()))
                .on_conflict_do_nothing(constraint="uq_g_aliases_entity_normalised")
            )

    async def export_aliases(self, org_id: str, kind: str | None = None) -> str:
        """Every alias as CSV with the columns ``kind,name,alias,lang`` (one row per alias, written
        values only: the romanised copies made for Devanagari aliases are left out)."""
        await rescope_org(self.s, org_id)
        q = (
            select(Entity.kind, Entity.name, Alias.alias, Alias.lang)
            .join(Alias, Alias.entity_id == Entity.id)
            .where(Entity.org_id == org_id, Alias.lang.is_distinct_from("und-Latn"))
            .order_by(Entity.kind, Entity.name, Alias.alias)
        )
        if kind:
            q = q.where(Entity.kind == kind)
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(ALIAS_CSV_COLUMNS)
        for row in await self.s.execute(q):
            w.writerow([row.kind, row.name, row.alias, row.lang or ""])
        return buf.getvalue()

    async def import_aliases(self, org_id: str, data: str) -> dict[str, int]:
        """Load ``kind,name,alias,lang`` CSV: each row adds ``alias`` to the entity of that kind and
        name, creating the entity when it is new. Safe to repeat. Returns the ``rows`` read and the
        ``entities`` created; a malformed file raises ``ValueError``."""
        reader = csv.DictReader(io.StringIO(data))
        if not reader.fieldnames or not {"kind", "name", "alias"} <= set(reader.fieldnames):
            raise ValueError("alias CSV needs the columns kind, name and alias")
        grouped: dict[tuple[str, str], list[AliasInput]] = {}
        for n, row in enumerate(reader, start=2):
            kind, name, alias = ((row.get(k) or "").strip() for k in ("kind", "name", "alias"))
            if not (kind and name and alias):
                raise ValueError(f"line {n}: kind, name and alias are required")
            lang = (row.get("lang") or "").strip() or None
            grouped.setdefault((kind, name), []).append((alias, lang))
        created = 0
        for (kind, name), aliases in grouped.items():
            before = await self._find_entity(org_id, kind, name, {})
            await self.upsert_entity(org_id, kind, name, aliases=aliases)
            created += before is None
        return {"rows": sum(len(v) for v in grouped.values()), "entities": created}

    async def resolve(
        self,
        org_id: str,
        mention: str,
        kind: str | None = None,
        lang: str | None = None,
        min_score: float = 0.4,
        limit: int = 5,
    ) -> list[Candidate]:
        """Entities a mention may refer to: exact alias matches first, then trigram look-alikes.

        Matches in ``lang`` rank above equal matches in other languages. Returns candidates; deciding
        between several is the caller's job (or an LLM's).
        """
        forms = [normalise(mention)]
        if (latin := normalise(romanise(mention))) not in forms:
            forms.append(latin)  # a Devanagari mention is also tried by its Latin spelling
        best: dict[uuid.UUID, tuple[Candidate, bool]] = {}
        for form in forms:
            for c, other in await self._resolve_form(org_id, form, kind, lang, min_score):
                if c.entity.id not in best or c.score > best[c.entity.id][0].score:
                    best[c.entity.id] = (c, other)
        found = sorted(best.values(), key=lambda t: (-t[0].score, t[1], t[0].entity.created_at))
        return [c for c, _ in found[:limit]]

    async def _resolve_form(
        self, org_id: str, norm: str, kind: str | None, lang: str | None, min_score: float
    ) -> list[tuple[Candidate, bool]]:
        await rescope_org(self.s, org_id)
        if not norm:
            return []
        rows = (
            await self.s.execute(
                text(
                    """
                    SELECT DISTINCT ON (e.id) e.id, a.alias, a.lang, similarity(a.normalised, :n) AS sim,
                           (a.normalised = :n) AS exact
                    FROM g_aliases a JOIN g_entities e ON e.id = a.entity_id
                    WHERE a.org_id = :org AND (CAST(:kind AS text) IS NULL OR e.kind = :kind)
                      AND (a.normalised = :n OR (a.normalised % :n AND similarity(a.normalised, :n) >= :min))
                    ORDER BY e.id, (a.normalised = :n) DESC, (a.lang IS NOT DISTINCT FROM :lang) DESC, sim DESC
                    """
                ),
                {"n": norm, "org": org_id, "kind": kind, "lang": lang, "min": min_score},
            )
        ).all()
        entities = {
            e.id: e
            for e in (
                await self.s.execute(select(Entity).where(Entity.id.in_([r.id for r in rows])))
            ).scalars()
        }
        other_lang = {r.id for r in rows if lang is not None and r.lang != lang}
        return [
            (
                Candidate(
                    entities[r.id],
                    1.0 if r.exact else float(r.sim),
                    r.alias,
                    "exact" if r.exact else "trigram",
                ),
                r.id in other_lang,
            )
            for r in rows
        ]

    # -- documents, claims, stances ----------------------------------------------------------------

    async def add_document(self, org_id: str, **fields: Any) -> Document:
        await rescope_org(self.s, org_id)
        doc = Document(org_id=org_id, **fields)
        self.s.add(doc)
        await self.s.flush()
        return doc

    async def add_claim(
        self,
        org_id: str,
        subject_id: uuid.UUID,
        predicate: str,
        text: str,
        *,
        object_id: uuid.UUID | None = None,
        object_value: Any = None,
        document_id: uuid.UUID | None = None,
        chunk_id: uuid.UUID | None = None,
        quote: tuple[int, int] | None = None,
        confidence: float | None = None,
        extracted_by: str | None = None,
        status: str = "auto",
    ) -> Claim:
        """A statement with its source: the document, the chunk and the character range quoted."""
        await rescope_org(self.s, org_id)
        if object_id is not None and object_value is not None:
            raise ValueError("a claim has an object entity or an object value, not both")
        claim = Claim(
            org_id=org_id,
            text=text,
            subject_id=subject_id,
            predicate=predicate,
            object_id=object_id,
            object_value=object_value,
            document_id=document_id,
            chunk_id=chunk_id,
            quote_start=quote[0] if quote else None,
            quote_end=quote[1] if quote else None,
            confidence=confidence,
            extracted_by=extracted_by,
            status=status,
        )
        self.s.add(claim)
        await self.s.flush()
        return claim

    async def set_status(self, org_id: str, claim_id: uuid.UUID, status: str) -> None:
        await rescope_org(self.s, org_id)
        await self.s.execute(
            update(Claim).where(Claim.org_id == org_id, Claim.id == claim_id).values(status=status)
        )

    async def set_stance(
        self,
        org_id: str,
        holder_id: uuid.UUID,
        topic_key: str,
        position: float | None,
        as_of: date,
        evidence_claim_id: uuid.UUID | None = None,
        label: str | None = None,
        confidence: float | None = None,
    ) -> Stance:
        """Record where ``holder_id`` stood on a topic on ``as_of``; earlier stances are kept."""
        await rescope_org(self.s, org_id)
        stance = Stance(
            org_id=org_id,
            holder_id=holder_id,
            topic_key=topic_key,
            position=position,
            label=label,
            as_of=as_of,
            evidence_claim_id=evidence_claim_id,
            confidence=confidence,
        )
        self.s.add(stance)
        await self.s.flush()
        return stance

    async def stances(self, org_id: str, topic_key: str, at: date | None = None) -> list[Stance]:
        """Each holder's latest stance on the topic (as of ``at`` when given)."""
        await rescope_org(self.s, org_id)
        q = select(Stance).where(Stance.org_id == org_id, Stance.topic_key == topic_key)
        if at:
            q = q.where(Stance.as_of <= at)
        q = q.distinct(Stance.holder_id).order_by(Stance.holder_id, Stance.as_of.desc())
        return list((await self.s.execute(q)).scalars())

    # -- links -----------------------------------------------------------------------------------

    async def link(
        self,
        org_id: str,
        src: Node | Entity | Document | Claim,
        rel: str,
        dst: Node | Entity | Document | Claim,
        valid_from: date | None = None,
        valid_to: date | None = None,
        evidence: uuid.UUID | None = None,
        attrs: Mapping[str, Any] | None = None,
        provenance: Provenance | None = None,
    ) -> Link:
        """Add an edge valid from ``valid_from`` up to, not including, ``valid_to``.

        ``provenance`` records the source document, extractor version and confidence. With
        ``require_provenance`` a link without all three is refused.

        For relations listed in ``exclusive``, links that are still open on ``valid_from`` and share
        the exclusive end are closed on that date, including one that starts that same day. A link
        added for an earlier date than one already there ends where the later one starts.
        """
        await rescope_org(self.s, org_id)
        s_kind, s_id = as_node(src)
        d_kind, d_id = as_node(dst)
        if provenance is not None:
            provenance.validate()
            if provenance.source_document_id is not None:
                found = await self.s.execute(
                    select(Document.id).where(
                        Document.org_id == org_id, Document.id == provenance.source_document_id
                    )
                )
                if found.scalar_one_or_none() is None:
                    raise ValueError("the source document is not in this organization")
        if self.require_provenance and (provenance is None or not provenance.complete):
            raise ValueError("this graph needs source document, extractor and confidence on a link")
        if valid_from and valid_to and valid_to < valid_from:
            raise ValueError("valid_to is before valid_from")
        side = self.exclusive.get(rel)
        if side and valid_from:
            kind, id_ = (s_kind, s_id) if side == "src" else (d_kind, d_id)
            same_end = (
                Link.org_id == org_id,
                Link.rel == rel,
                getattr(Link, f"{side}_kind") == kind,
                getattr(Link, f"{side}_id") == id_,
            )
            later = (
                await self.s.execute(
                    select(func.min(Link.valid_from)).where(*same_end, Link.valid_from > valid_from)
                )
            ).scalar_one()
            await self.s.execute(
                update(Link)
                .where(
                    *same_end,
                    or_(Link.valid_to.is_(None), Link.valid_to > valid_from),
                    or_(Link.valid_from.is_(None), Link.valid_from <= valid_from),
                )
                .values(valid_to=valid_from)
            )
            if later and (valid_to is None or valid_to > later):
                valid_to = later
        row = Link(
            org_id=org_id,
            src_kind=s_kind,
            src_id=s_id,
            rel=rel,
            dst_kind=d_kind,
            dst_id=d_id,
            valid_from=valid_from,
            valid_to=valid_to,
            evidence_claim_id=evidence,
            attrs={
                **(attrs or {}),
                **({PROVENANCE_KEY: provenance.as_dict()} if provenance else {}),
            },
        )
        self.s.add(row)
        await self.s.flush()
        return row

    async def end_link(self, org_id: str, link_id: uuid.UUID, on: date) -> None:
        await rescope_org(self.s, org_id)
        await self.s.execute(
            update(Link).where(Link.org_id == org_id, Link.id == link_id).values(valid_to=on)
        )

    # -- queries ---------------------------------------------------------------------------------

    async def valid_at(
        self,
        org_id: str,
        node: Node | Entity | Document | Claim,
        rel: str,
        at: date,
    ) -> list[Edge]:
        """Edges of ``rel`` touching ``node`` that were valid on ``at``."""
        await rescope_org(self.s, org_id)
        kind, id_ = as_node(node)
        rows = await self.s.execute(
            text(
                f"""
                SELECT {_EDGE_COLS} FROM g_links l
                WHERE l.org_id = :org AND l.rel = :rel AND {_VALID}
                  AND ((l.src_kind = :kind AND l.src_id = :id) OR (l.dst_kind = :kind AND l.dst_id = :id))
                ORDER BY l.valid_from NULLS FIRST, l.created_at
                """
            ),
            {"org": org_id, "rel": rel, "at": at, "kind": kind, "id": id_},
        )
        return [_edge(r, 0) for r in rows]

    async def holders(
        self,
        org_id: str,
        role: Node | Entity,
        at: date,
        rel: str = "holds_role",
    ) -> list[Entity]:
        """Entities linked to ``role`` by ``rel`` on ``at``: who held the position on that date."""
        await rescope_org(self.s, org_id)
        kind, id_ = as_node(role)
        q = (
            select(Entity)
            .join(Link, and_(Link.src_kind == "entity", Link.src_id == Entity.id))
            .where(
                Link.org_id == org_id,
                Link.rel == rel,
                Link.dst_kind == kind,
                Link.dst_id == id_,
                or_(Link.valid_from.is_(None), Link.valid_from <= at),
                or_(Link.valid_to.is_(None), Link.valid_to > at),
            )
            .order_by(Link.valid_from.nulls_first(), Link.created_at)
        )
        return list((await self.s.execute(q)).scalars())

    async def neighbours(
        self,
        org_id: str,
        node: Node | Entity | Document | Claim,
        rels: Sequence[str] | None = None,
        depth: int = 1,
        at: date | None = None,
    ) -> list[Edge]:
        """Edges within ``depth`` hops of ``node`` in either direction, nearest first.

        Each node is visited once per route, so cycles end. ``at`` keeps only edges valid on that date.
        """
        await rescope_org(self.s, org_id)
        kind, id_ = as_node(node)
        rows = await self.s.execute(
            text(
                f"""
                WITH RECURSIVE walk(kind, id, depth, visited, link_id) AS (
                  SELECT CAST(:kind AS text), CAST(:id AS uuid), 0,
                         ARRAY[CAST(:kind AS text) || ':' || CAST(:id AS text)], CAST(NULL AS uuid)
                  UNION ALL
                  SELECT o.kind, o.id, w.depth + 1, w.visited || (o.kind || ':' || o.id::text), l.id
                  FROM walk w
                  JOIN g_links l ON l.org_id = :org
                   AND ((l.src_kind = w.kind AND l.src_id = w.id) OR (l.dst_kind = w.kind AND l.dst_id = w.id))
                  CROSS JOIN LATERAL (
                    SELECT CASE WHEN l.src_kind = w.kind AND l.src_id = w.id THEN l.dst_kind ELSE l.src_kind END AS kind,
                           CASE WHEN l.src_kind = w.kind AND l.src_id = w.id THEN l.dst_id ELSE l.src_id END AS id
                  ) o
                  WHERE w.depth < :depth AND {_RELS} AND {_VALID}
                    AND NOT (o.kind || ':' || o.id::text) = ANY(w.visited)
                )
                SELECT {_EDGE_COLS}, d.depth
                FROM (SELECT link_id, min(depth) AS depth FROM walk WHERE link_id IS NOT NULL GROUP BY link_id) d
                JOIN g_links l ON l.id = d.link_id
                ORDER BY d.depth, l.created_at, l.id
                """
            ),
            {
                "org": org_id,
                "kind": kind,
                "id": str(id_),
                "depth": max(0, depth),
                "rels": list(rels) if rels else None,
                "at": at,
            },
        )
        return [_edge(r, r.depth) for r in rows]

    async def chain(
        self,
        org_id: str,
        node: Node | Entity | Document | Claim,
        rels: Sequence[str] = ("cites", "amends", "repeals", "overrules"),
        direction: Literal["out", "in"] = "out",
        max_depth: int = 5,
        at: date | None = None,
        limit: int = 1000,
    ) -> list[Edge]:
        """Follow ``rels`` links one way from ``node``: ``out`` goes from a link's source to its
        target (what this document cites), ``in`` goes back (what cites it).

        Edges come nearest first with ``depth`` set to the hop count (``max_depth`` is capped at 20).
        A node is never revisited on one route, so cycles end, and an edge reached by several routes
        appears once. ``at`` keeps only edges valid on that date.
        """
        if direction not in ("out", "in"):
            raise ValueError("direction must be 'out' or 'in'")
        if not rels:
            raise ValueError("rels must name at least one relation")
        await rescope_org(self.s, org_id)
        kind, id_ = as_node(node)
        here, there = ("src", "dst") if direction == "out" else ("dst", "src")
        rows = await self.s.execute(
            text(
                f"""
                WITH RECURSIVE walk(kind, id, depth, visited, link_id) AS (
                  SELECT CAST(:kind AS text), CAST(:id AS uuid), 0,
                         ARRAY[CAST(:kind AS text) || ':' || CAST(:id AS text)], CAST(NULL AS uuid)
                  UNION ALL
                  SELECT l.{there}_kind, l.{there}_id, w.depth + 1,
                         w.visited || (l.{there}_kind || ':' || l.{there}_id::text), l.id
                  FROM walk w
                  JOIN g_links l ON l.org_id = :org AND l.{here}_kind = w.kind AND l.{here}_id = w.id
                  WHERE w.depth < :depth AND {_RELS} AND {_VALID}
                    AND NOT (l.{there}_kind || ':' || l.{there}_id::text) = ANY(w.visited)
                )
                SELECT {_EDGE_COLS}, d.depth
                FROM (SELECT link_id, min(depth) AS depth FROM walk WHERE link_id IS NOT NULL GROUP BY link_id) d
                JOIN g_links l ON l.id = d.link_id
                ORDER BY d.depth, l.created_at, l.id
                LIMIT :limit
                """
            ),
            {
                "org": org_id,
                "kind": kind,
                "id": str(id_),
                "depth": min(max(0, max_depth), 20),
                "rels": list(rels),
                "at": at,
                "limit": limit,
            },
        )
        return [_edge(r, r.depth) for r in rows]

    async def paths(
        self,
        org_id: str,
        a: Node | Entity | Document | Claim,
        b: Node | Entity | Document | Claim,
        max_hops: int = 3,
        rels: Sequence[str] | None = None,
        at: date | None = None,
        limit: int = 10,
    ) -> list[Path]:
        """Shortest routes from ``a`` to ``b`` (up to ``max_hops`` edges), never revisiting a node."""
        await rescope_org(self.s, org_id)
        (ak, ai), (bk, bi) = as_node(a), as_node(b)
        rows = (
            await self.s.execute(
                text(
                    f"""
                    WITH RECURSIVE walk(kind, id, depth, nodes, links) AS (
                      SELECT CAST(:ak AS text), CAST(:ai AS uuid), 0,
                             ARRAY[CAST(:ak AS text) || ':' || CAST(:ai AS text)], ARRAY[]::uuid[]
                      UNION ALL
                      SELECT o.kind, o.id, w.depth + 1, w.nodes || (o.kind || ':' || o.id::text), w.links || l.id
                      FROM walk w
                      JOIN g_links l ON l.org_id = :org
                       AND ((l.src_kind = w.kind AND l.src_id = w.id) OR (l.dst_kind = w.kind AND l.dst_id = w.id))
                      CROSS JOIN LATERAL (
                        SELECT CASE WHEN l.src_kind = w.kind AND l.src_id = w.id THEN l.dst_kind ELSE l.src_kind END AS kind,
                               CASE WHEN l.src_kind = w.kind AND l.src_id = w.id THEN l.dst_id ELSE l.src_id END AS id
                      ) o
                      WHERE w.depth < :hops AND NOT (w.kind = :bk AND w.id = CAST(:bi AS uuid))
                        AND {_RELS} AND {_VALID}
                        AND NOT (o.kind || ':' || o.id::text) = ANY(w.nodes)
                    )
                    SELECT nodes, links FROM walk
                    WHERE kind = :bk AND id = CAST(:bi AS uuid) AND depth > 0
                    ORDER BY depth LIMIT :limit
                    """
                ),
                {
                    "org": org_id,
                    "ak": ak,
                    "ai": str(ai),
                    "bk": bk,
                    "bi": str(bi),
                    "hops": max(0, max_hops),
                    "rels": list(rels) if rels else None,
                    "at": at,
                    "limit": limit,
                },
            )
        ).all()
        ids = {i for r in rows for i in r.links}
        edges = {
            e.id: e
            for e in (
                _edge(r)
                for r in await self.s.execute(
                    text(
                        f"SELECT {_EDGE_COLS} FROM g_links l WHERE l.id = ANY(CAST(:ids AS uuid[]))"
                    ),
                    {"ids": [str(i) for i in ids]},
                )
            )
        }
        return [Path([_parse_key(k) for k in r.nodes], [edges[i] for i in r.links]) for r in rows]

    # -- document versions ------------------------------------------------------------------------

    async def supersede(
        self,
        org_id: str,
        old: Document | uuid.UUID,
        new: Document | uuid.UUID,
        on: date | None = None,
        attrs: Mapping[str, Any] | None = None,
    ) -> Link:
        """Record that ``new`` replaces ``old`` from ``on`` (default: ``new``'s ``published_at``,
        else today): a ``supersedes`` link from the new document to the old one.

        An older document has one successor at a time, so superseding it again from a later date
        closes the earlier link on that date. A document cannot supersede itself, and a link that
        would close a loop (the old one already replaces the new one, directly or through others)
        is refused. Claims on the old document are kept; use :meth:`current` and :meth:`versions`
        to find which version stands.
        """
        await rescope_org(self.s, org_id)
        old_doc, new_doc = await self._document(org_id, old), await self._document(org_id, new)
        if old_doc.id == new_doc.id:
            raise ValueError("a document cannot supersede itself")
        if old_doc.id in {d.id for d in await self._successors(org_id, new_doc.id, None)}:
            raise ValueError(
                "that would make a loop: the old document already replaces the new one"
            )
        start = on or new_doc.published_at or date.today()
        await self.s.execute(
            update(Link)
            .where(
                Link.org_id == org_id,
                Link.rel == SUPERSEDES,
                Link.dst_kind == "document",
                Link.dst_id == old_doc.id,
                or_(Link.valid_to.is_(None), Link.valid_to > start),
                or_(Link.valid_from.is_(None), Link.valid_from < start),
            )
            .values(valid_to=start)
        )
        row = Link(
            org_id=org_id,
            src_kind="document",
            src_id=new_doc.id,
            rel=SUPERSEDES,
            dst_kind="document",
            dst_id=old_doc.id,
            valid_from=start,
            attrs=dict(attrs or {}),
        )
        self.s.add(row)
        await self.s.flush()
        return row

    async def current(
        self, org_id: str, doc: Document | uuid.UUID, at: date | None = None
    ) -> Document:
        """The version of ``doc`` that stood on ``at`` (default: now): follows ``supersedes`` links
        forward from it. A document nothing replaces is its own current version."""
        await rescope_org(self.s, org_id)
        start = await self._document(org_id, doc)
        chain = await self._successors(org_id, start.id, at or date.today())
        return chain[-1] if chain else start

    async def versions(
        self, org_id: str, doc: Document | uuid.UUID, at: date | None = None
    ) -> list[Document]:
        """Every version in ``doc``'s chain as it stood on ``at`` (default: now), oldest first."""
        await rescope_org(self.s, org_id)
        when = at or date.today()
        start = await self._document(org_id, doc)
        older: list[Document] = []
        seen = {start.id}
        cur = start.id
        for _ in range(_MAX_VERSIONS):
            row = (
                await self.s.execute(
                    select(Document)
                    .join(Link, and_(Link.dst_kind == "document", Link.dst_id == Document.id))
                    .where(
                        Link.org_id == org_id,
                        Link.rel == SUPERSEDES,
                        Link.src_kind == "document",
                        Link.src_id == cur,
                        or_(Link.valid_from.is_(None), Link.valid_from <= when),
                        or_(Link.valid_to.is_(None), Link.valid_to > when),
                    )
                    .order_by(Link.valid_from.desc().nulls_last(), Link.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if row is None or row.id in seen:
                break
            older.append(row)
            seen.add(row.id)
            cur = row.id
        return [*reversed(older), start, *await self._successors(org_id, start.id, when)]

    async def _document(self, org_id: str, doc: Document | uuid.UUID) -> Document:
        doc_id = doc.id if isinstance(doc, Document) else doc
        found = (
            await self.s.execute(
                select(Document).where(Document.org_id == org_id, Document.id == doc_id)
            )
        ).scalar_one_or_none()
        if found is None:
            raise LookupError(f"no document {doc_id} in this organization")
        return found

    async def _successors(self, org_id: str, doc_id: uuid.UUID, at: date | None) -> list[Document]:
        """Documents that replace ``doc_id`` in turn, nearest first. With ``at`` None, links still
        open (no end date) count, whatever their start."""
        out: list[Document] = []
        seen = {doc_id}
        cur = doc_id
        for _ in range(_MAX_VERSIONS):
            q = (
                select(Document)
                .join(Link, and_(Link.src_kind == "document", Link.src_id == Document.id))
                .where(
                    Link.org_id == org_id,
                    Link.rel == SUPERSEDES,
                    Link.dst_kind == "document",
                    Link.dst_id == cur,
                )
                .order_by(Link.valid_from.desc().nulls_last(), Link.created_at.desc())
                .limit(1)
            )
            if at is None:
                q = q.where(Link.valid_to.is_(None))
            else:
                q = q.where(
                    or_(Link.valid_from.is_(None), Link.valid_from <= at),
                    or_(Link.valid_to.is_(None), Link.valid_to > at),
                )
            nxt = (await self.s.execute(q)).scalar_one_or_none()
            if nxt is None or nxt.id in seen:
                break
            out.append(nxt)
            seen.add(nxt.id)
            cur = nxt.id
        return out

    # -- search and deletion -----------------------------------------------------------------------

    async def search_entities(
        self, org_id: str, q: str, kind: str | None = None, limit: int = 20
    ) -> list[Entity]:
        """Entities whose alias contains the text (case and accent insensitive)."""
        await rescope_org(self.s, org_id)
        norm = normalise(q)
        stmt = (
            select(Entity)
            .join(Alias, Alias.entity_id == Entity.id)
            .where(
                Entity.org_id == org_id,
                Alias.normalised.like(f"%{_like_escape(norm)}%", escape="\\"),
            )
            .group_by(Entity.id)
            .order_by(Entity.name)
            .limit(limit)
        )
        if kind:
            stmt = stmt.where(Entity.kind == kind)
        return list((await self.s.execute(stmt)).scalars())

    async def delete_org(self, org_id: str) -> None:
        """Remove everything an organization has in the graph (organization deletion)."""
        await rescope_org(self.s, org_id)
        from .models import Enrichment, Observation, Series

        for model in (
            Observation,
            Series,
            Enrichment,
            Stance,
            Link,
            Claim,
            Document,
            Alias,
            Entity,
        ):
            await self.s.execute(delete(model).where(model.org_id == org_id))


def _like_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
