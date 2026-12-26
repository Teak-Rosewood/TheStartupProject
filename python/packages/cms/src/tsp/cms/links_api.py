"""``/cms/links``: what the link checker found, and a check on demand."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from .api import Principal
from .links import ItemReport, LinkChecker
from .service import CmsError

State = Literal["ok", "broken", "unreachable", "restricted"]


class LinkOut(BaseModel):
    url: str
    kind: Literal["internal", "external"]
    state: State
    status: int | None = Field(
        description="the HTTP status of an external link; none when there was no answer"
    )
    detail: str


class ProblemLink(LinkOut):
    item_id: str
    slug: str
    checked_at: datetime


class ProblemsOut(BaseModel):
    count: int
    links: list[ProblemLink]


class CheckOut(BaseModel):
    item_id: str
    slug: str
    problems: int
    links: list[LinkOut]


def _link(r: Any) -> LinkOut:
    return LinkOut(url=r.url, kind=r.kind, state=r.state, status=r.status, detail=r.detail)


def build_links_router(
    principal: Callable[..., Any],
    session: Callable[..., Any],
    checker_factory: Callable[[AsyncSession], LinkChecker],
) -> APIRouter:
    """``GET /cms/links`` lists the organization's broken and unreachable links (editor or
    reviewer); ``POST /cms/items/{id}/links/check`` checks one published story now (editor)."""
    r = APIRouter(prefix="/cms")

    @r.get("/links")
    async def problems(
        state: Annotated[list[State] | None, Query()] = None,
        limit: Annotated[int, Query(ge=1, le=500)] = 200,
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> ProblemsOut:
        """Links the last check found broken or unreachable (or the states you ask for), with the
        story they are in."""
        if not p.roles & {"editor", "reviewer"}:
            raise HTTPException(403, "needs the editor or reviewer role")
        rows = await checker_factory(s).problems(
            p.org_id, states=tuple(state or ("broken", "unreachable")), limit=limit
        )
        links = [
            ProblemLink(
                **_link(lc).model_dump(),
                item_id=str(lc.item_id),
                slug=slug,
                checked_at=lc.checked_at,
            )
            for lc, slug in rows
        ]
        return ProblemsOut(count=len(links), links=links)

    @r.post("/items/{item_id}/links/check")
    async def check(
        item_id: uuid.UUID, p: Principal = Depends(principal), s: AsyncSession = Depends(session)
    ) -> CheckOut:
        """Check the links of one published story now and store the result."""
        if "editor" not in p.roles:
            raise HTTPException(403, "needs the editor role")
        try:
            rep: ItemReport = await checker_factory(s).check_item(p.org_id, item_id)
        except LookupError as e:
            raise HTTPException(404, str(e)) from e
        except CmsError as e:
            raise HTTPException(409, str(e)) from e
        return CheckOut(
            item_id=str(rep.item_id), slug=rep.slug, problems=len(rep.problems),
            links=[_link(x) for x in rep.results],
        )  # fmt: skip

    return r
