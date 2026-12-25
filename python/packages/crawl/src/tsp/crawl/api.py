from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.audit import Actor
from tsp.vector import VectorError

from .models import CrawlPage, CrawlSource
from .service import CrawlService


class SourceIn(BaseModel):
    collection: str
    seed_url: str = Field(max_length=2000)
    sitemap_url: str | None = Field(default=None, max_length=2000)
    include: list[str] = []
    exclude: list[str] = []
    max_depth: int = Field(default=2, ge=0, le=10)
    max_pages: int = Field(default=500, ge=1, le=10_000)
    render: str = "never"
    refresh_hours: int = Field(default=168, ge=1)


class SourcePatch(BaseModel):
    status: str


class SourceOut(BaseModel):
    id: str
    collection_id: str
    seed_url: str
    sitemap_url: str | None
    include: list[str]
    exclude: list[str]
    max_depth: int
    max_pages: int
    render: str
    refresh_hours: int
    status: str
    last_run_at: datetime | None
    created_at: datetime


class PageOut(BaseModel):
    id: str
    url: str
    final_url: str | None
    depth: int
    status: str
    error: str | None
    http_status: int | None
    fetched_at: datetime | None
    document_id: str | None = Field(description="The vector document made from the page, if any")
    change: str | None = Field(default=None, description="new, changed, unchanged or gone")
    changed_at: datetime | None = None


class SourceSummary(BaseModel):
    pages: int
    by_change: dict[str, int]
    changed_since: int | None
    last_plan: dict[str, Any] | None


class Queued(BaseModel):
    queued: bool


class Deleting(BaseModel):
    deleting: bool


def _http(e: VectorError) -> HTTPException:
    return HTTPException(e.status, detail={"type": e.type, "message": str(e)})


def _source(s: CrawlSource) -> SourceOut:
    return SourceOut.model_validate({
        "id": s.id, "collection_id": s.collection_id, "seed_url": s.seed_url,
        "sitemap_url": s.sitemap_url, "include": s.include, "exclude": s.exclude,
        "max_depth": s.max_depth, "max_pages": s.max_pages, "render": s.render,
        "refresh_hours": s.refresh_hours, "status": s.status, "last_run_at": s.last_run_at,
        "created_at": s.created_at,
    })  # fmt: skip


def _page(p: CrawlPage) -> PageOut:
    return PageOut.model_validate({
        "id": p.id, "url": p.url, "final_url": p.final_url, "depth": p.depth, "status": p.status,
        "error": p.error, "http_status": p.http_status, "fetched_at": p.fetched_at,
        "document_id": p.vector_document_id, "change": p.change, "changed_at": p.changed_at,
    })  # fmt: skip


def build_router(
    svc: CrawlService,
    account: Callable[..., Any],
    org_member: Callable[[str], Callable[..., Any]],
    session: Callable[..., Any],
    *,
    killed: Callable[[AsyncSession], Awaitable[bool]] | None = None,
) -> APIRouter:
    """Routes under ``/orgs/{org_id}/crawl``. Members read; admins add, pause, recrawl and delete.
    ``killed`` lets a kill switch (flag ``kill:crawl``) stop changes."""
    r = APIRouter(prefix="/orgs/{org_id}/crawl")
    member, admin = org_member("member"), org_member("admin")

    async def live(s: AsyncSession) -> None:
        if killed and await killed(s):
            raise HTTPException(
                503,
                detail={
                    "type": "feature_disabled",
                    "message": "crawling is temporarily unavailable",
                },
            )

    @r.post("/sources", status_code=201)
    async def create(
        org_id: str, body: SourceIn, request: Request, u: Any = Depends(account),
        _: Any = Depends(admin), s: AsyncSession = Depends(session),
    ) -> SourceOut:  # fmt: skip
        await live(s)
        try:
            src = await svc.create_source(
                s, org_id, **body.model_dump(), user_sub=u.sub, actor=Actor(u.sub), request=request
            )
        except VectorError as e:
            raise _http(e) from e
        return _source(src)

    @r.get("/sources")
    async def list_sources(
        org_id: str, _: Any = Depends(member), s: AsyncSession = Depends(session)
    ) -> list[SourceOut]:
        return [_source(x) for x in await svc.sources(s, org_id)]

    @r.get("/sources/{source_id}/pages")
    async def pages(
        org_id: str, source_id: str, status: str | None = None, limit: int = 100, offset: int = 0,
        _: Any = Depends(member), s: AsyncSession = Depends(session),
    ) -> list[PageOut]:  # fmt: skip
        try:
            rows = await svc.pages(s, org_id, source_id, status=status, limit=limit, offset=offset)
        except VectorError as e:
            raise _http(e) from e
        return [_page(p) for p in rows]

    @r.get("/sources/{source_id}/changes")
    async def changes(
        org_id: str, source_id: str, since: datetime | None = None, kind: list[str] | None = None,
        limit: int = 100, _: Any = Depends(member), s: AsyncSession = Depends(session),
    ) -> list[PageOut]:  # fmt: skip
        try:
            rows = await svc.changes(s, org_id, source_id, since=since, kinds=kind, limit=limit)
        except VectorError as e:
            raise _http(e) from e
        return [_page(p) for p in rows]

    @r.get("/sources/{source_id}/summary")
    async def summary(
        org_id: str, source_id: str, since: datetime | None = None,
        _: Any = Depends(member), s: AsyncSession = Depends(session),
    ) -> SourceSummary:  # fmt: skip
        try:
            return SourceSummary.model_validate(
                await svc.summary(s, org_id, source_id, since=since)
            )
        except VectorError as e:
            raise _http(e) from e

    @r.post("/sources/{source_id}/recrawl", status_code=202)
    async def recrawl(
        org_id: str, source_id: str, _: Any = Depends(admin), s: AsyncSession = Depends(session)
    ) -> Queued:
        await live(s)
        try:
            await svc.recrawl(s, org_id, source_id)
        except VectorError as e:
            raise _http(e) from e
        return Queued(queued=True)

    @r.patch("/sources/{source_id}")
    async def patch(
        org_id: str, source_id: str, body: SourcePatch, u: Any = Depends(account),
        _: Any = Depends(admin), s: AsyncSession = Depends(session),
    ) -> SourceOut:  # fmt: skip
        try:
            return _source(
                await svc.set_status(s, org_id, source_id, body.status, actor=Actor(u.sub))
            )
        except VectorError as e:
            raise _http(e) from e

    @r.delete("/sources/{source_id}", status_code=202)
    async def delete(
        org_id: str, source_id: str, request: Request, u: Any = Depends(account),
        _: Any = Depends(admin), s: AsyncSession = Depends(session),
    ) -> Deleting:  # fmt: skip
        try:
            await svc.delete_source(s, org_id, source_id, actor=Actor(u.sub), request=request)
        except VectorError as e:
            raise _http(e) from e
        return Deleting(deleting=True)

    return r
