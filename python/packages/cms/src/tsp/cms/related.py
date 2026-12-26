"""Related stories: shared topics, similar meaning, and an editor's own pins.

``Related.suggest`` ranks the organization's published stories against one story:

- **Pins** come first, in the editor's order (``pin``), whatever their scores.
- The rest are scored ``tag_weight * (shared topics / topics of either)`` plus, with an ``embed``
  function, ``similarity_weight * cosine(title and summary vectors)``; a story scoring under
  ``min_score`` is left out, so a loosely similar story never fills a slot. Without ``embed`` only
  topics count.

``embed`` is ``async (texts) -> vectors``; for ``tsp.vector``'s embedder write a one-line adapter
that calls it with your model and returns its vectors. Vectors are kept per version in memory, so a
story is embedded once per process until it is republished. Only the newest ``pool`` published
stories are compared (200 by default), which keeps the cost of a request bounded.

Give ``CmsService(related=Related(...))`` and ``CmsService.related`` (and so the public
``/stories/{slug}/related`` route) uses it.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.audit import Actor, record
from tsp.db import rescope_org

from .models import Item, RelatedPin, Version

Embed = Callable[[list[str]], Awaitable[Sequence[Sequence[float]]]]
MAX_PINS = 6


class RelatedError(Exception):
    pass


@dataclass(frozen=True)
class Suggestion:
    item: Item
    version: Version
    score: float
    shared_topics: tuple[str, ...] = ()
    similarity: float | None = None
    pinned: bool = False


def _cos(a: Sequence[float], b: Sequence[float]) -> float:
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b, strict=True)) / (na * nb) if na and nb else 0.0


def _text(v: Version) -> str:
    return f"{v.title}\n{v.summary}".strip()


@dataclass
class Related:
    embed: Embed | None = None
    tag_weight: float = 1.0
    similarity_weight: float = 1.0
    min_score: float = 0.15
    pool: int = 200
    _vectors: dict[uuid.UUID, Sequence[float]] = field(default_factory=dict, repr=False)

    async def _published(self, s: AsyncSession, item: Item) -> list[tuple[Item, Version]]:
        await rescope_org(s, item.org_id)
        rows = await s.execute(
            select(Item, Version)
            .join(Version, Version.id == Item.published_version_id)
            .where(
                Item.org_id == item.org_id,
                Item.state == "published",
                Item.published_version_id.is_not(None),
                Item.id != item.id,
            )
            .order_by(Item.published_at.desc().nulls_last(), Item.id)
            .limit(self.pool)
        )
        return [(i, v) for i, v in rows.all()]

    async def _vecs(self, versions: Sequence[Version]) -> dict[uuid.UUID, Sequence[float]]:
        assert self.embed is not None
        todo = [v for v in versions if v.id not in self._vectors]
        if todo:
            out = await self.embed([_text(v) for v in todo])
            if len(out) != len(todo):
                raise RelatedError("the embedder returned the wrong number of vectors")
            for v, vec in zip(todo, out, strict=True):
                self._vectors[v.id] = list(vec)
        return {v.id: self._vectors[v.id] for v in versions}

    async def suggest(self, s: AsyncSession, item: Item, *, limit: int = 3) -> list[Suggestion]:
        """Up to ``limit`` published stories to show with ``item``: its pins, then the best scores."""
        pins = await self.pins(s, item)
        pool = await self._published(s, item)
        by_id = {i.id: (i, v) for i, v in pool}
        out = [
            Suggestion(i, v, 1.0, tuple(sorted(set(i.topics) & set(item.topics))), None, True)
            for pid in pins
            if (got := by_id.get(pid)) is not None
            for i, v in [got]
        ]
        taken = {x.item.id for x in out}
        rest = [(i, v) for i, v in pool if i.id not in taken]
        mine = None
        vecs: dict[uuid.UUID, Sequence[float]] = {}
        if self.embed is not None and rest and (item.published_version_id is not None):
            me = (
                await s.execute(select(Version).where(Version.id == item.published_version_id))
            ).scalar_one_or_none()
            if me is not None:
                vecs = await self._vecs([me, *[v for _, v in rest]])
                mine = vecs[me.id]
        scored: list[Suggestion] = []
        for i, v in rest:
            shared = sorted(set(i.topics) & set(item.topics))
            union = set(i.topics) | set(item.topics)
            score = self.tag_weight * (len(shared) / len(union) if union else 0.0)
            sim = None
            if mine is not None:
                sim = max(0.0, _cos(mine, vecs[v.id]))
                score += self.similarity_weight * sim
            if score >= self.min_score:
                scored.append(
                    Suggestion(
                        i, v, round(score, 4), tuple(shared), None if sim is None else round(sim, 4)
                    )
                )
        scored.sort(
            key=lambda x: (
                -x.score,
                -(x.item.published_at.timestamp() if x.item.published_at else 0),
                str(x.item.id),
            )
        )
        return (out + scored)[:limit]

    # -- pins ----------------------------------------------------------------------------------

    async def pins(self, s: AsyncSession, item: Item) -> list[uuid.UUID]:
        """The ids pinned under ``item``, in order (whether or not they are published now)."""
        await rescope_org(s, item.org_id)
        rows = await s.execute(
            select(RelatedPin.related_id)
            .where(RelatedPin.item_id == item.id)
            .order_by(RelatedPin.position, RelatedPin.id)
        )
        return list(rows.scalars())

    async def set_pins(
        self,
        s: AsyncSession,
        org_id: str,
        item_id: uuid.UUID,
        related_ids: Sequence[uuid.UUID],
        actor: Actor,
    ) -> list[uuid.UUID]:
        """Replace the pins under a story with ``related_ids``, in that order. Each must be a
        different story of the same organization."""
        await rescope_org(s, org_id)
        ids = list(dict.fromkeys(related_ids))
        if len(ids) > MAX_PINS:
            raise RelatedError(f"a story takes at most {MAX_PINS} pins")
        item = (
            await s.execute(select(Item).where(Item.id == item_id, Item.org_id == org_id))
        ).scalar_one_or_none()
        if item is None:
            raise LookupError("no such item")
        if item_id in ids:
            raise RelatedError("a story cannot be pinned to itself")
        if ids:
            found = set(
                (
                    await s.execute(select(Item.id).where(Item.org_id == org_id, Item.id.in_(ids)))
                ).scalars()
            )
            if missing := [i for i in ids if i not in found]:
                raise RelatedError(f"no such story: {missing[0]}")
        before = await self.pins(s, item)
        if before != ids:
            await s.execute(delete(RelatedPin).where(RelatedPin.item_id == item_id))
            for n, rid in enumerate(ids):
                s.add(
                    RelatedPin(
                        org_id=org_id,
                        item_id=item_id,
                        related_id=rid,
                        position=n,
                        pinned_by=actor.sub,
                    )
                )
            await s.flush()
            await record(
                s, "cms.item.related_pins", actor=actor, target=("cms_item", str(item_id)),
                org_id=org_id, slug=item.slug, pins=[str(i) for i in ids],
            )  # fmt: skip
        return ids

    async def pinned_count(self, s: AsyncSession, org_id: str) -> int:
        await rescope_org(s, org_id)
        return int(
            (
                await s.execute(
                    select(func.count()).select_from(RelatedPin).where(RelatedPin.org_id == org_id)
                )
            ).scalar_one()
        )
