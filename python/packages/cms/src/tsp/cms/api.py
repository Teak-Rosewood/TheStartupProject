from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.audit import Actor

from .models import Item, Version
from .service import CmsError, CmsService, PublishBlocked


@dataclass(frozen=True)
class Principal:
    """The signed-in editor: their organization, user id and CMS roles (``editor``, ``reviewer``)."""

    org_id: str
    sub: str
    roles: frozenset[str]


class ItemBody(BaseModel):
    type: str
    slug: str = Field(min_length=1, max_length=200, pattern=r"^[a-z0-9][a-z0-9-]*$")
    primary_lang: str = "en"


class VersionBody(BaseModel):
    lang: str
    title: str
    body: list[dict[str, Any]]
    summary: str = ""
    author_kind: str = "human"
    disclosures: list[dict[str, Any]] = []
    change_note: str = ""


class CorrectionBody(BaseModel):
    """Required when the item is already published: what changed, for readers."""

    kind: str | None = None
    public_note: str | None = None
    internal_note: str = ""


class ScheduleBody(CorrectionBody):
    at: datetime


class ReviewBody(BaseModel):
    decision: str
    reason: str = ""


class ReasonBody(BaseModel):
    reason: str = Field(min_length=1)


class ItemOut(BaseModel):
    """An item as the editor API returns it."""

    id: str
    type: str
    slug: str
    state: str
    lang: str
    current_version_id: str | None
    published_version_id: str | None
    publish_at: datetime | None
    lifecycle: str
    review_due_at: datetime | None
    frozen_at: datetime | None
    frozen_reason: str | None


class VersionSummary(BaseModel):
    id: str
    number: int
    lang: str
    title: str
    author_kind: str


class ItemDetail(ItemOut):
    versions: list[VersionSummary]


class ItemSummary(ItemOut):
    """A row of the items list: the item plus its current version's title and when it was saved."""

    title: str
    updated_at: datetime | None


class ItemPage(BaseModel):
    items: list[ItemSummary]
    total: int


class VersionOut(VersionSummary):
    """One version with its full content."""

    body: list[dict[str, Any]]
    summary: str
    disclosures: list[dict[str, Any]]
    change_note: str
    created_by: str | None
    created_at: datetime


ItemState = Literal["draft", "in_review", "approved", "scheduled", "published", "unpublished"]


class VersionRef(BaseModel):
    id: str
    number: int


class PublicCorrection(BaseModel):
    """One entry of the public corrections and updates log. Never carries the internal note."""

    id: str
    slug: str
    type: str
    title: str
    kind: str = Field(description="correction, clarification or update")
    note: str
    at: datetime
    from_version: str | None
    to_version: str | None


class CorrectionsLog(BaseModel):
    corrections: list[PublicCorrection]


class NoteRef(BaseModel):
    id: str
    kind: str


def _item(i: Item) -> ItemOut:
    return ItemOut(
        id=str(i.id), type=i.type, slug=i.slug, state=i.state, lang=i.primary_lang,
        current_version_id=str(i.current_version_id) if i.current_version_id else None,
        published_version_id=str(i.published_version_id) if i.published_version_id else None,
        publish_at=i.publish_at, lifecycle=i.lifecycle, review_due_at=i.review_due_at,
        frozen_at=i.frozen_at, frozen_reason=i.frozen_reason,
    )  # fmt: skip


def _version(v: Version) -> VersionOut:
    return VersionOut(
        id=str(v.id), number=v.number, lang=v.lang, title=v.title, author_kind=v.author_kind,
        body=v.body, summary=v.summary, disclosures=v.disclosures, change_note=v.change_note,
        created_by=v.created_by, created_at=v.created_at,
    )  # fmt: skip


def build_router(
    principal: Callable[..., Any],
    session: Callable[..., Any],
    service_factory: Callable[[AsyncSession], CmsService] = CmsService,
) -> APIRouter:
    """Editor API under ``/cms``. ``editor`` may create, edit and submit; ``reviewer`` may approve,
    request changes, schedule, publish and unpublish. Someone can hold both roles; the service still
    refuses to let a version be approved by its own author."""
    r = APIRouter(prefix="/cms")

    def need(p: Principal, role: str) -> Actor:
        if role not in p.roles:
            raise HTTPException(403, f"needs the {role} role")
        return Actor(p.sub, role)

    async def call(coro: Any) -> Any:
        try:
            return await coro
        except LookupError as e:
            raise HTTPException(404, str(e)) from e
        except PublishBlocked as e:
            raise HTTPException(
                409,
                {
                    "message": "publishing is blocked",
                    "failed": [{"check": n, "details": res.details} for n, res in e.failed],
                },
            ) from e
        except CmsError as e:
            raise HTTPException(409, str(e)) from e

    @r.post("/items", status_code=201)
    async def create(
        body: ItemBody, p: Principal = Depends(principal), s: AsyncSession = Depends(session)
    ) -> ItemOut:
        need(p, "editor")
        return _item(
            await call(
                service_factory(s).create(
                    p.org_id, body.type, body.slug, p.sub, primary_lang=body.primary_lang
                )
            )
        )

    def can_read(p: Principal) -> None:
        if not p.roles & {"editor", "reviewer"}:
            raise HTTPException(403, "needs the editor or reviewer role")

    @r.get("/items")
    async def list_items(
        state: Annotated[list[ItemState] | None, Query()] = None,
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> ItemPage:
        """The organization's items, newest first. Repeat ``state`` to filter, e.g.
        ``?state=in_review`` for the review queue."""
        can_read(p)
        rows, total = await service_factory(s).list_items(
            p.org_id, states=state or (), limit=limit, offset=offset
        )
        return ItemPage(
            items=[
                ItemSummary(
                    **_item(i).model_dump(),
                    title=v.title if v else "",
                    updated_at=v.created_at if v else None,
                )
                for i, v in rows
            ],
            total=total,
        )

    @r.get("/items/{item_id}")
    async def read(
        item_id: uuid.UUID, p: Principal = Depends(principal), s: AsyncSession = Depends(session)
    ) -> ItemDetail:
        can_read(p)
        svc = service_factory(s)
        item = await call(svc.get(p.org_id, item_id))
        vs = await svc.versions(p.org_id, item_id)
        return ItemDetail(
            **_item(item).model_dump(),
            versions=[
                VersionSummary(
                    id=str(v.id),
                    number=v.number,
                    lang=v.lang,
                    title=v.title,
                    author_kind=v.author_kind,
                )
                for v in vs
            ],
        )

    @r.get("/items/{item_id}/versions/{version_id}")
    async def read_version(
        item_id: uuid.UUID,
        version_id: uuid.UUID,
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> VersionOut:
        can_read(p)
        return _version(await call(service_factory(s).version(p.org_id, item_id, version_id)))

    @r.post("/items/{item_id}/versions", status_code=201)
    async def save(
        item_id: uuid.UUID,
        body: VersionBody,
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> VersionRef:
        need(p, "editor")
        v = await call(
            service_factory(s).save_version(
                p.org_id, item_id, body.lang, created_by=p.sub, **body.model_dump(exclude={"lang"})
            )
        )
        return VersionRef(id=str(v.id), number=v.number)

    @r.post("/items/{item_id}/submit")
    async def submit(
        item_id: uuid.UUID, p: Principal = Depends(principal), s: AsyncSession = Depends(session)
    ) -> ItemOut:
        return _item(await call(service_factory(s).submit(p.org_id, item_id, need(p, "editor"))))

    @r.post("/items/{item_id}/approve")
    async def approve(
        item_id: uuid.UUID, p: Principal = Depends(principal), s: AsyncSession = Depends(session)
    ) -> ItemOut:
        return _item(await call(service_factory(s).approve(p.org_id, item_id, need(p, "reviewer"))))

    @r.post("/items/{item_id}/request-changes")
    async def changes(
        item_id: uuid.UUID,
        body: ReasonBody,
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> ItemOut:
        return _item(
            await call(
                service_factory(s).request_changes(
                    p.org_id, item_id, need(p, "reviewer"), body.reason
                )
            )
        )

    @r.post("/items/{item_id}/schedule")
    async def schedule(
        item_id: uuid.UUID,
        body: ScheduleBody,
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> ItemOut:
        return _item(
            await call(
                service_factory(s).schedule(
                    p.org_id,
                    item_id,
                    body.at,
                    need(p, "reviewer"),
                    kind=body.kind,
                    public_note=body.public_note,
                    internal_note=body.internal_note,
                )
            )
        )

    @r.post("/items/{item_id}/publish")
    async def publish(
        item_id: uuid.UUID,
        body: CorrectionBody | None = None,
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> ItemOut:
        b = body or CorrectionBody()
        return _item(
            await call(
                service_factory(s).publish(
                    p.org_id,
                    item_id,
                    need(p, "reviewer"),
                    kind=b.kind,
                    public_note=b.public_note,
                    internal_note=b.internal_note,
                )
            )
        )

    @r.post("/items/{item_id}/review")
    async def review(
        item_id: uuid.UUID,
        body: ReviewBody,
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> ItemOut:
        """Decide a due review: ``living`` (a new cycle starts) or ``frozen`` (a public note says so)."""
        return _item(
            await call(
                service_factory(s).decide_review(
                    p.org_id, item_id, body.decision, need(p, "reviewer"), body.reason
                )
            )
        )

    @r.post("/items/{item_id}/unfreeze")
    async def unfreeze(
        item_id: uuid.UUID,
        body: ReasonBody,
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> ItemOut:
        return _item(
            await call(
                service_factory(s).unfreeze(p.org_id, item_id, need(p, "reviewer"), body.reason)
            )
        )

    @r.post("/items/{item_id}/notes", status_code=201)
    async def note(
        item_id: uuid.UUID,
        body: CorrectionBody,
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> NoteRef:
        """A clarification or correction note without a new version."""
        c = await call(
            service_factory(s).add_note(
                p.org_id,
                item_id,
                body.kind or "",
                body.public_note or "",
                need(p, "reviewer"),
                internal_note=body.internal_note,
            )
        )
        return NoteRef(id=str(c.id), kind=c.kind)

    @r.post("/items/{item_id}/unpublish")
    async def unpublish(
        item_id: uuid.UUID,
        body: ReasonBody,
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> ItemOut:
        return _item(
            await call(
                service_factory(s).unpublish(p.org_id, item_id, body.reason, need(p, "reviewer"))
            )
        )

    return r


def _rss(title: str, link: str, entries: list[dict[str, Any]], base_url: str) -> str:
    from email.utils import format_datetime
    from xml.sax.saxutils import escape

    items = "".join(
        f"<item><title>{escape(e['kind'].capitalize() + ': ' + e['title'])}</title>"
        f"<link>{escape(base_url.rstrip('/') + '/' + e['slug'])}</link>"
        f'<guid isPermaLink="false">{e["id"]}</guid>'
        f"<pubDate>{format_datetime(e['at'])}</pubDate>"
        f"<description>{escape(e['note'])}</description></item>"
        for e in entries
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<rss version="2.0"><channel><title>{escape(title)}</title><link>{escape(link)}</link>'
        f"<description>{escape(title)}</description>{items}</channel></rss>"
    )


def build_public_router(
    session: Callable[..., Any],
    org: str | Callable[[Request], str],
    *,
    base_url: str,
    title: str = "Corrections and updates",
    service_factory: Callable[[AsyncSession], CmsService] = CmsService,
) -> APIRouter:
    """Unauthenticated, cacheable corrections log for readers and feed readers. ``org`` is the
    publishing organization (a fixed id, or a function of the request such as the Host header).
    Only entries of published items appear, and never the internal note."""
    r = APIRouter(prefix="/public/cms")

    def org_of(request: Request) -> str:
        return org(request) if callable(org) else org

    async def fetch(request: Request, s: AsyncSession, slug: str | None) -> list[dict[str, Any]]:
        entries = await service_factory(s).corrections(org_of(request), slug)
        if slug is not None and not entries:
            try:
                await service_factory(s).by_slug(org_of(request), slug)
            except LookupError as e:
                raise HTTPException(404, "not found") from e
        return entries

    def cache(resp: Response) -> None:
        resp.headers["Cache-Control"] = "public, max-age=300"

    @r.get("/corrections")
    async def feed(
        request: Request, response: Response, s: AsyncSession = Depends(session)
    ) -> CorrectionsLog:
        cache(response)
        return CorrectionsLog.model_validate({"corrections": await fetch(request, s, None)})

    @r.get("/corrections.rss")
    async def feed_rss(request: Request, s: AsyncSession = Depends(session)) -> Response:
        xml = _rss(title, base_url, await fetch(request, s, None), base_url)
        return Response(
            xml, media_type="application/rss+xml", headers={"Cache-Control": "public, max-age=300"}
        )

    @r.get("/items/{slug}/corrections")
    async def item_log(
        slug: str, request: Request, response: Response, s: AsyncSession = Depends(session)
    ) -> CorrectionsLog:
        cache(response)
        return CorrectionsLog.model_validate({"corrections": await fetch(request, s, slug)})

    @r.get("/items/{slug}/corrections.rss")
    async def item_rss(slug: str, request: Request, s: AsyncSession = Depends(session)) -> Response:
        xml = _rss(
            f"{title}: {slug}",
            f"{base_url.rstrip('/')}/{slug}",
            await fetch(request, s, slug),
            base_url,
        )
        return Response(
            xml, media_type="application/rss+xml", headers={"Cache-Control": "public, max-age=300"}
        )

    return r
