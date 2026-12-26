"""``/cms/items/{id}/related``: what is suggested under a story, and the editor's pins."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.audit import Actor

from .api import Principal
from .related import Related, RelatedError
from .service import CmsService


class SuggestionOut(BaseModel):
    item_id: str
    slug: str
    title: str
    score: float
    pinned: bool
    shared_topics: list[str]
    similarity: float | None = Field(
        description="how close the meaning is, 0 to 1; none without an embedder"
    )


class SuggestionsOut(BaseModel):
    pins: list[str] = Field(description="the ids pinned under this story, in order")
    suggestions: list[SuggestionOut]


class PinsBody(BaseModel):
    item_ids: list[uuid.UUID] = Field(max_length=6, description="stories to show first, in order")


def build_related_router(
    principal: Callable[..., Any],
    session: Callable[..., Any],
    related: Related,
    service_factory: Callable[[AsyncSession], CmsService] = CmsService,
) -> APIRouter:
    """``GET /cms/items/{id}/related`` (editor or reviewer) shows the suggestions with their scores
    and why; ``PUT /cms/items/{id}/related/pins`` (editor) replaces the story's pins."""
    r = APIRouter(prefix="/cms")

    @r.get("/items/{item_id}/related")
    async def suggestions(
        item_id: uuid.UUID,
        limit: Annotated[int, Query(ge=1, le=12)] = 6,
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> SuggestionsOut:
        if not p.roles & {"editor", "reviewer"}:
            raise HTTPException(403, "needs the editor or reviewer role")
        try:
            item = await service_factory(s).get(p.org_id, item_id)
        except LookupError as e:
            raise HTTPException(404, str(e)) from e
        got = await related.suggest(s, item, limit=limit)
        return SuggestionsOut(
            pins=[str(i) for i in await related.pins(s, item)],
            suggestions=[
                SuggestionOut(
                    item_id=str(x.item.id), slug=x.item.slug, title=x.version.title, score=x.score,
                    pinned=x.pinned, shared_topics=list(x.shared_topics), similarity=x.similarity,
                )
                for x in got
            ],
        )  # fmt: skip

    @r.put("/items/{item_id}/related/pins")
    async def pin(
        item_id: uuid.UUID,
        body: PinsBody,
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> SuggestionsOut:
        if "editor" not in p.roles:
            raise HTTPException(403, "needs the editor role")
        try:
            await related.set_pins(s, p.org_id, item_id, body.item_ids, Actor(p.sub, "editor"))
            item = await service_factory(s).get(p.org_id, item_id)
        except LookupError as e:
            raise HTTPException(404, str(e)) from e
        except RelatedError as e:
            raise HTTPException(422, str(e)) from e
        return await suggestions(item.id, 6, p, s)

    return r
