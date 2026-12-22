"""Feed the knowledge graph from the other libraries.

- ``ingest_source_items``: every item a ``tsp.sources`` source stored becomes a graph document, an
  entity for what it describes (a recipe, in the sample) and an ``about`` link to each trends topic
  whose keywords its title matches. Re-fetched items whose content changed update their document.
- ``record_trend_scores``: the ``notify`` hook of ``TrendsService``. Each new candidate's score is
  kept as a daily observation of the series ``trends.<topic>`` (``trends.<topic>.<region>`` for a
  regional one), so the graph remembers how interest moved after the candidate list is pruned.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import date

from sqlalchemy import Text, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.db import Database, rescope_org, scope_org
from tsp.graph import Document, Entity, GraphService, SeriesService
from tsp.sources import Source
from tsp.sources.models import Item as SourceItem
from tsp.trends import CandidateRow, Topic, TopicRow

log = logging.getLogger("tsp_worker.knowledge")

REF_PREFIX = "src_items:"


@dataclass
class IngestResult:
    new: int = 0
    updated: int = 0


async def _topics(session: AsyncSession, org_id: str) -> list[Topic]:
    rows = (
        await session.execute(
            select(TopicRow).where(TopicRow.org_id == org_id, TopicRow.active.is_(True))
        )
    ).scalars()
    return [Topic(r.id, r.key, r.label, tuple(r.keywords)) for r in rows]


async def ingest_source_items(
    session: AsyncSession,
    org_id: str,
    source_keys: Sequence[str],
    *,
    entity_kind: str = "recipe",
    batch: int = 200,
) -> IngestResult:
    """Bring up to ``batch`` new or changed source items into the graph, oldest first.

    Safe to repeat: an item is matched to its document by ``source_ref`` and only rewritten when its
    checksum changed. Links are added for new items only, so a re-fetch does not duplicate them."""
    await rescope_org(session, org_id)  # sources, topics and graph rows are per organization
    ref = func.concat(REF_PREFIX, cast(SourceItem.id, Text))
    rows = (
        await session.execute(
            select(SourceItem, Source.key, Source.languages, Document)
            .join(Source, Source.id == SourceItem.source_id)
            .outerjoin(Document, (Document.org_id == org_id) & (Document.source_ref == ref))
            .where(Source.key.in_(list(source_keys)))
            .where(or_(Source.org_id.is_(None), Source.org_id == org_id))
            .where(
                or_(
                    Document.id.is_(None),
                    Document.attrs["checksum"].astext.is_distinct_from(SourceItem.checksum),
                )
            )
            .order_by(SourceItem.fetched_at, SourceItem.id)
            .limit(batch)
        )
    ).all()
    if not rows:
        return IngestResult()
    g = GraphService(session)
    topics = await _topics(session, org_id)
    topic_entities: dict[str, Entity] = {}
    result = IngestResult()
    for item, key, languages, doc in rows:
        title = str((item.meta or {}).get("title") or item.external_id)
        lang = languages[0] if languages else None
        attrs = {"checksum": item.checksum, "url": item.url, "raw_uri": item.raw_uri}
        if doc is not None:
            doc.title, doc.attrs = title, {**doc.attrs, **attrs}
            result.updated += 1
            continue
        seen = item.fetched_at.date()
        doc = await g.add_document(
            org_id,
            source_ref=f"{REF_PREFIX}{item.id}",
            title=title,
            published_at=seen,
            kind=f"{key}/{item.stream}",
            lang=lang,
            attrs=attrs,
        )
        entity = await g.upsert_entity(
            org_id,
            entity_kind,
            title,
            external_ids={key: item.external_id},
            attrs={"url": item.url} if item.url else {},
            lang=lang,
        )
        await g.link(org_id, entity, "described_in", doc, valid_from=seen)
        for t in topics:
            if not t.matches(title):
                continue
            if t.key not in topic_entities:
                topic_entities[t.key] = await g.upsert_entity(
                    org_id, "topic", t.label, external_ids={"trends_topic": t.key}
                )
            await g.link(org_id, entity, "about", topic_entities[t.key], valid_from=seen)
        result.new += 1
    return result


def series_key(topic_key: str, region: str = "") -> str:
    return f"trends.{topic_key}" + (f".{region.lower()}" if region else "")


def trend_score_recorder(
    db: Database,
) -> Callable[[str, date, Sequence[CandidateRow]], Awaitable[None]]:
    """``TrendsService(notify=...)``: keep each new topic candidate's score in the graph.

    Candidates for emerging terms (no topic) are left out: they have no stable key to hang a series
    on until an editor turns them into a topic."""

    async def record(org_id: str, day: date, candidates: Sequence[CandidateRow]) -> None:
        with_topic = [c for c in candidates if c.topic_id]
        if not with_topic:
            return
        async with db.session() as s:
            await scope_org(s, org_id)
            keys = dict(
                (
                    await s.execute(
                        select(TopicRow.id, TopicRow.key).where(
                            TopicRow.id.in_([c.topic_id for c in with_topic])
                        )
                    )
                ).all()
            )
            sv = SeriesService(s)
            for c in with_topic:
                topic_key = keys.get(c.topic_id or "")
                if topic_key is None:
                    continue
                series = await sv.upsert_series(
                    org_id,
                    series_key(topic_key, c.region),
                    f"Interest in {c.label}" + (f" ({c.region})" if c.region else ""),
                    unit="z-score",
                    frequency="daily",
                    source_ref="tsp.trends",
                    attrs={"topic": topic_key, "region": c.region},
                )
                await sv.add_observations(
                    org_id,
                    series.id,
                    [
                        {
                            "period_start": day,
                            "value": c.score,
                            "estimate_type": "actual",
                            "vintage": day,
                            "attrs": {"components": c.components},
                        }
                    ],
                )
        log.info("recorded %d trend scores for %s on %s", len(with_topic), org_id, day)

    return record
