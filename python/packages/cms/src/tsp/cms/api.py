from __future__ import annotations

import math
import unicodedata
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.audit import Actor

from .embargo import embargo_of
from . import feeds
from .models import Item, Variant, Version, Window
from .service import CmsError, CmsService, PublishBlocked, Translator
from .windows import WindowExists, Windows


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


class TemplateBlockOut(BaseModel):
    type: str
    required: bool
    max: int | None
    label: str
    placeholder: dict[str, Any]


class TemplateOut(BaseModel):
    type: str = Field(description="The story type this template is for")
    blocks: list[TemplateBlockOut]


class FromTemplateBody(ItemBody):
    title: str = Field(default="", max_length=300)


class TopicsBody(BaseModel):
    topics: list[str] = Field(max_length=50)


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


Rule = Annotated[str, Field(min_length=1, max_length=50)]


class WindowBody(BaseModel):
    """A restricted-mode window: while it runs, items of ``block_types`` cannot publish and every
    item needs each attestation in ``require_check`` recorded in ``attrs["attested"]``."""

    name: str = Field(min_length=1, max_length=100)
    starts_at: datetime
    ends_at: datetime
    region: str | None = Field(default=None, min_length=1, max_length=35)
    block_types: list[Rule] = Field(default=[], max_length=20)
    require_check: list[Rule] = Field(default=[], max_length=20)


class WindowOut(BaseModel):
    name: str
    starts_at: datetime
    ends_at: datetime
    region: str | None
    block_types: list[str]
    require_check: list[str]
    running: bool


class ReviewBody(BaseModel):
    decision: Literal["living", "frozen"]
    reason: str = ""


class EmbargoBody(BaseModel):
    until: datetime | None = Field(
        default=None, description="timezone-aware time to show the story from; empty lifts it"
    )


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
    embargo_until: datetime | None = Field(
        default=None, description="hidden from readers until then"
    )
    lifecycle: str
    review_due_at: datetime | None
    frozen_at: datetime | None
    frozen_reason: str | None
    topics: list[str]


class VersionSummary(BaseModel):
    id: str
    number: int
    lang: str
    title: str
    author_kind: str


class VariantOut(BaseModel):
    """The latest version of an item in one language: ``draft``, ``ready`` or ``published``."""

    lang: str
    state: Literal["draft", "ready", "published"]
    version_id: str


class TranslatedOut(BaseModel):
    """A machine-translated draft: the variant, its new version and any glossary terms missed."""

    variant: VariantOut
    version_id: str
    missing_terms: list[str]


class ItemDetail(ItemOut):
    versions: list[VersionSummary]
    variants: list[VariantOut]


class TextChange(BaseModel):
    old: str
    new: str


class BlockChange(BaseModel):
    """A run of body blocks that differs: ``replace`` (old blocks became new ones), ``delete``
    (old blocks are gone, ``new`` is empty) or ``insert`` (``old`` is empty)."""

    op: Literal["replace", "delete", "insert"]
    old: list[dict[str, Any]]
    new: list[dict[str, Any]]


class VersionDiff(BaseModel):
    """What changed from one version of an item to another. Unchanged blocks are left out."""

    from_version: VersionSummary
    to_version: VersionSummary
    title: TextChange | None
    summary: TextChange | None
    changes: list[BlockChange]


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


class StoryAccess(BaseModel):
    """Whether this reader gets the whole story, as the app's access check decided (a paywall)."""

    full: bool
    reason: str = Field(description="why, e.g. free_quota, entitled, gift, crawler or wall")
    remaining: int = Field(
        default=-1, description="further new stories this window; -1 = unmetered"
    )
    wall: Literal["hard", "soft"] | None = None
    require_account: bool = Field(default=False, description="the wall is: create a free account")
    receipt: bool = Field(
        default=False,
        description="a read receipt was started for this signed-in reader, so the page may send "
        "reading pings for the story's id",
    )


class PublicStorySummary(BaseModel):
    """A published story in a list, in its primary language."""

    id: str
    slug: str
    type: str
    lang: str
    title: str
    summary: str
    published_at: datetime | None
    reading_seconds: int
    topics: list[str]


class PublicStoryPage(BaseModel):
    stories: list[PublicStorySummary]
    total: int


class PublicStoryList(BaseModel):
    stories: list[PublicStorySummary]


class PublicSeries(BaseModel):
    slug: str
    title: str
    description: str
    stories: list[PublicStorySummary] = Field(description="published stories only, in series order")


class SeriesBody(BaseModel):
    slug: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=2000)


class SeriesItemsBody(BaseModel):
    item_ids: list[uuid.UUID] = Field(max_length=200, description="every story, in order")


class SeriesOut(BaseModel):
    id: str
    slug: str
    title: str
    description: str
    stories: int


class TopicCount(BaseModel):
    topic: str
    count: int


class PublicTopics(BaseModel):
    topics: list[TopicCount] = Field(description="the most used first")


class MonthCount(BaseModel):
    month: str = Field(description="as 2026-12, in the publication's time zone")
    count: int


class PublicMonths(BaseModel):
    months: list[MonthCount] = Field(description="newest first")


class PublicStory(PublicStorySummary):
    """A published story as readers see it: never a draft, the internal notes or who saved it."""

    version_id: str
    langs: list[str] = Field(description="languages it is published in, the primary one first")
    updated_at: datetime = Field(description="when the published version was saved")
    author_kind: str = Field(description="human, ai or mixed")
    disclosures: list[dict[str, Any]]
    body: list[dict[str, Any]] = Field(description="every block, or the first few when preview")
    preview: bool = False
    access: StoryAccess | None = Field(
        default=None, description="the access check's decision; absent when the app has none"
    )


@dataclass(frozen=True)
class ServedStory:
    """What an access check gets to decide on (see ``build_public_router``)."""

    item_id: str
    org_id: str
    type: str
    version_id: str
    lang: str
    reading_seconds: int
    topic: str = ""  # the story's first topic, for a paywall that meters per topic


StoryCheck = Callable[[ServedStory], Awaitable[StoryAccess | None]]


def _words(block: Any) -> int:
    if isinstance(block, str):
        return len(block.split())
    if isinstance(block, list):
        return sum(_words(b) for b in block)
    if isinstance(block, dict):
        return sum(_words(block.get(k)) for k in ("text", "items", "caption") if block.get(k))
    return 0


def reading_seconds(body: list[Any], *, wpm: int = 200, minimum: int = 30) -> int:
    """About how long ``body`` takes to read at ``wpm`` words a minute, and never under ``minimum``."""
    return max(minimum, math.ceil(_words(body) * 60 / wpm))


async def _no_check() -> None:
    return None


class NoteRef(BaseModel):
    id: str
    kind: str


def _item(i: Item) -> ItemOut:
    return ItemOut(
        id=str(i.id), type=i.type, slug=i.slug, state=i.state, lang=i.primary_lang,
        current_version_id=str(i.current_version_id) if i.current_version_id else None,
        published_version_id=str(i.published_version_id) if i.published_version_id else None,
        publish_at=i.publish_at, embargo_until=embargo_of(i), lifecycle=i.lifecycle, review_due_at=i.review_due_at,
        frozen_at=i.frozen_at, frozen_reason=i.frozen_reason, topics=list(i.topics),
    )  # fmt: skip


def _variant(v: Variant) -> VariantOut:
    return VariantOut.model_validate(
        {"lang": v.lang, "state": v.state, "version_id": str(v.version_id)}
    )


def _summary(v: Version) -> VersionSummary:
    return VersionSummary(
        id=str(v.id), number=v.number, lang=v.lang, title=v.title, author_kind=v.author_kind
    )


def _template(story_type: str, templates: Any) -> TemplateOut:
    t = templates.get(story_type)
    return TemplateOut(
        type=story_type,
        blocks=[
            TemplateBlockOut(
                type=b.type, required=b.required, max=b.max, label=b.name,
                placeholder=dict(b.placeholder),
            )
            for b in (t.blocks if t else ())
        ],
    )  # fmt: skip


def _version(v: Version) -> VersionOut:
    return VersionOut(
        id=str(v.id), number=v.number, lang=v.lang, title=v.title, author_kind=v.author_kind,
        body=v.body, summary=v.summary, disclosures=v.disclosures, change_note=v.change_note,
        created_by=v.created_by, created_at=v.created_at,
    )  # fmt: skip


def _window(w: Window, now: datetime) -> WindowOut:
    rules = w.rules or {}
    return WindowOut(
        name=w.name, starts_at=w.starts_at, ends_at=w.ends_at, region=w.region,
        block_types=list(rules.get("block_types", [])),
        require_check=list(rules.get("require_check", [])),
        running=w.starts_at <= now < w.ends_at,
    )  # fmt: skip


def build_router(
    principal: Callable[..., Any],
    session: Callable[..., Any],
    service_factory: Callable[[AsyncSession], CmsService] = CmsService,
    *,
    translate: Translator | None = None,
) -> APIRouter:
    """Editor API under ``/cms``. ``editor`` may create, edit and submit; ``reviewer`` may approve,
    request changes, schedule, publish and unpublish. With ``translate``, editors can also draft a
    language by machine translation (``POST /cms/items/{id}/variants/{lang}/translate``). Someone can hold both roles; the service still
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

    @r.post("/items/from-template", status_code=201)
    async def create_from_template(
        body: FromTemplateBody,
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> VersionOut:
        """A new item whose first version already has the type's blocks in place."""
        need(p, "editor")
        _, v = await call(
            service_factory(s).start_from_template(
                p.org_id, body.type, body.slug, p.sub, title=body.title, lang=body.primary_lang
            )
        )
        return _version(v)

    @r.get("/templates")
    async def list_templates(
        p: Principal = Depends(principal), s: AsyncSession = Depends(session)
    ) -> list[TemplateOut]:
        """The story templates: which blocks each type has and which must be filled in to submit."""
        need(p, "editor")
        t = service_factory(s).templates
        return [_template(k, t) for k in t.types()]

    def can_read(p: Principal) -> None:
        if not p.roles & {"editor", "reviewer"}:
            raise HTTPException(403, "needs the editor or reviewer role")

    @r.get("/items")
    async def list_items(
        state: Annotated[list[ItemState] | None, Query()] = None,
        review_due: bool = False,
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> ItemPage:
        """The organization's items, newest first. Repeat ``state`` to filter, e.g.
        ``?state=in_review`` for the review queue. ``?review_due=true`` lists published stories
        whose review date has passed, the longest overdue first."""
        can_read(p)
        rows, total = await service_factory(s).list_items(
            p.org_id, states=state or (), review_due=review_due, limit=limit, offset=offset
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
        variants = sorted(
            (await svc.variants(item.id)).values(),
            key=lambda v: (v.lang != item.primary_lang, v.lang),
        )
        return ItemDetail(
            **_item(item).model_dump(),
            versions=[_summary(v) for v in vs],
            variants=[_variant(v) for v in variants],
        )

    @r.get("/series")
    async def list_series(
        p: Principal = Depends(principal), s: AsyncSession = Depends(session)
    ) -> list[SeriesOut]:
        can_read(p)
        rows = await call(service_factory(s).list_series(p.org_id))
        return [
            SeriesOut(
                id=str(x.id), slug=x.slug, title=x.title, description=x.description, stories=n
            )
            for x, n in rows
        ]

    @r.post("/series", status_code=201)
    async def create_series(
        body: SeriesBody, p: Principal = Depends(principal), s: AsyncSession = Depends(session)
    ) -> SeriesOut:
        x = await call(
            service_factory(s).create_series(
                p.org_id, body.slug, body.title, need(p, "editor"), body.description
            )
        )
        return SeriesOut(
            id=str(x.id), slug=x.slug, title=x.title, description=x.description, stories=0
        )

    @r.put("/series/{series_id}/items")
    async def set_series_items(
        series_id: uuid.UUID,
        body: SeriesItemsBody,
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> SeriesItemsBody:
        """Set the series' stories and their order. A story can be in one series only."""
        ids = await call(
            service_factory(s).set_series_items(
                p.org_id, series_id, body.item_ids, need(p, "editor")
            )
        )
        return SeriesItemsBody(item_ids=ids)

    @r.put("/items/{item_id}/topics")
    async def topics(
        item_id: uuid.UUID,
        body: TopicsBody,
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> ItemOut:
        """Replace the story's topics: at most 10, each at most 40 characters, kept in lowercase.
        Readers see the change at once, without review."""
        actor = need(p, "editor")
        return _item(
            await call(service_factory(s).set_topics(p.org_id, item_id, body.topics, actor))
        )

    @r.post("/items/{item_id}/variants/{lang}/ready")
    async def variant_ready(
        item_id: uuid.UUID,
        lang: Annotated[str, Path(min_length=2, max_length=35)],
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> VariantOut:
        """Mark the latest version in ``lang`` ready to ship. Publish checks such as
        ``AllVariantsReady`` look at this; saving a new version in ``lang`` makes it a draft
        again."""
        actor = need(p, "editor")
        return _variant(
            await call(service_factory(s).mark_variant_ready(p.org_id, item_id, lang, actor))
        )

    @r.post("/items/{item_id}/variants/{lang}/translate")
    async def variant_translate(
        item_id: uuid.UUID,
        lang: Annotated[str, Path(min_length=2, max_length=35)],
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> TranslatedOut:
        """Draft ``lang`` by machine-translating the primary language's latest version. The draft
        is marked as AI-written with a disclosure, and an editor still marks it ready."""
        actor = need(p, "editor")
        if translate is None:
            raise HTTPException(404, "machine translation is not set up")
        svc = service_factory(s)
        v, missing = await call(
            svc.draft_translation(p.org_id, item_id, lang, translate, actor=actor)
        )
        var = (await svc.variants(item_id))[lang]
        return TranslatedOut(variant=_variant(var), version_id=str(v.id), missing_terms=missing)

    @r.get("/items/{item_id}/versions/{version_id}")
    async def read_version(
        item_id: uuid.UUID,
        version_id: uuid.UUID,
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> VersionOut:
        can_read(p)
        return _version(await call(service_factory(s).version(p.org_id, item_id, version_id)))

    @r.get("/items/{item_id}/diff")
    async def diff(
        item_id: uuid.UUID,
        from_version: uuid.UUID,
        to_version: uuid.UUID,
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> VersionDiff:
        """Compare two versions of the item, block by block."""
        can_read(p)
        svc = service_factory(s)
        d = await call(svc.diff(p.org_id, from_version, to_version, item_id=item_id))
        a = await call(svc.version(p.org_id, item_id, from_version))
        b = await call(svc.version(p.org_id, item_id, to_version))
        return VersionDiff(
            from_version=_summary(a),
            to_version=_summary(b),
            title=TextChange(old=d.title[0], new=d.title[1]) if d.title else None,
            summary=TextChange(old=d.summary[0], new=d.summary[1]) if d.summary else None,
            changes=[BlockChange(op=op, old=old, new=new) for op, old, new in d.ops],
        )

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

    @r.post("/items/{item_id}/versions/{version_id}/restore", status_code=201)
    async def restore(
        item_id: uuid.UUID,
        version_id: uuid.UUID,
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> VersionRef:
        """Copy an older version into a new draft version; nothing is overwritten."""
        v = await call(
            service_factory(s).restore_version(p.org_id, item_id, version_id, need(p, "editor"))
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

    @r.put("/items/{item_id}/embargo")
    async def embargo(
        item_id: uuid.UUID,
        body: EmbargoBody,
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> ItemOut:
        """Keep a story from readers (lists, pages, feeds) until a time; reviewers only."""
        item = await call(
            service_factory(s).set_embargo(p.org_id, item_id, body.until, need(p, "reviewer"))
        )
        return _item(item)

    @r.post("/items/{item_id}/unschedule")
    async def unschedule(
        item_id: uuid.UUID, p: Principal = Depends(principal), s: AsyncSession = Depends(session)
    ) -> ItemOut:
        """Take a scheduled item off the schedule; it goes back to ``approved``."""
        return _item(
            await call(service_factory(s).unschedule(p.org_id, item_id, need(p, "reviewer")))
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

    @r.get("/windows")
    async def list_windows(
        p: Principal = Depends(principal), s: AsyncSession = Depends(session)
    ) -> list[WindowOut]:
        """The organization's restricted-mode windows, the latest to start first."""
        can_read(p)
        now = datetime.now(UTC)
        return [_window(w, now) for w in await Windows(s).all(p.org_id)]

    @r.post("/windows", status_code=201)
    async def create_window(
        body: WindowBody, p: Principal = Depends(principal), s: AsyncSession = Depends(session)
    ) -> WindowOut:
        """Start a restricted-mode window (reviewers). Times need a timezone; the name must be new."""
        actor = need(p, "reviewer")
        rules: dict[str, Any] = {}
        if body.block_types:
            rules["block_types"] = sorted(set(body.block_types))
        if body.require_check:
            rules["require_check"] = sorted(set(body.require_check))
        try:
            w = await Windows(s).create(
                p.org_id, body.name.strip(), body.starts_at, body.ends_at,
                region=body.region, rules=rules, actor=actor,
            )  # fmt: skip
        except WindowExists as e:
            raise HTTPException(409, str(e)) from e
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        return _window(w, datetime.now(UTC))

    @r.delete("/windows/{name}", status_code=204)
    async def delete_window(
        name: Annotated[str, Path(min_length=1, max_length=100)],
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> Response:
        """Remove a window (reviewers). Its rules stop applying at once."""
        actor = need(p, "reviewer")
        if not await Windows(s).delete(p.org_id, name, actor=actor):
            raise HTTPException(404, "no window by that name")
        return Response(status_code=204)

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


# A year of 1900 to 2199, so that the end of the month is still a date.
_MONTH = r"^(19|20|21)\d{2}-(0[1-9]|1[0-2])$"

_RSS: dict[int | str, dict[str, Any]] = {
    200: {"content": {"application/rss+xml": {"schema": {"type": "string"}}}},
    304: {"description": "The reader's copy is current (ETag or Last-Modified matched)"},
}
_ATOM: dict[int | str, dict[str, Any]] = {
    200: {"content": {"application/atom+xml": {"schema": {"type": "string"}}}},
    304: {"description": "The reader's copy is current (ETag or Last-Modified matched)"},
}
_JSON_FEED: dict[int | str, dict[str, Any]] = {
    200: {"content": {"application/feed+json": {"schema": {"type": "string"}}}},
    304: {"description": "The reader's copy is current (ETag or Last-Modified matched)"},
}


def build_public_router(
    session: Callable[..., Any],
    org: str | Callable[[Request], str],
    *,
    base_url: str,
    title: str = "Corrections and updates",
    stories_title: str = "Latest stories",
    service_factory: Callable[[AsyncSession], CmsService] = CmsService,
    access: Callable[..., Any] | None = None,
    preview_blocks: int = 2,
    timezone: str = "UTC",
) -> APIRouter:
    """Unauthenticated routes for readers: published stories and the corrections log (with RSS).
    ``org`` is the publishing organization (a fixed id, or a function of the request such as the
    Host header). Only published items appear, and never a draft, an internal note or who saved it.

    ``GET /public/cms/stories`` lists published stories, newest first, and searches them (``q``)
    or narrows them by ``type``, ``topic`` and ``month``; ``GET
    /public/cms/stories/{slug}?lang=`` returns one (its published variant in ``lang`` when there is
    one, else the primary language), and ``.../related`` the stories that share its topics.
    ``GET /public/cms/stories.rss?topic=&lang=&limit=`` is the newest 30 as a feed (titles and summaries only,
    linking to ``base_url/slug``), and ``stories.atom`` and ``stories.json`` (JSON Feed 1.1) are the same feed in
    those formats; ``lang`` keeps the stories published in that language, shown in it. Feeds carry ``ETag`` and
    ``Last-Modified`` and answer 304 to a reader that has the current copy. ``GET /public/cms/topics`` and ``/months`` list what there is to browse; months are those of
    ``timezone`` (an IANA name). Nothing here writes content.

    ``access`` is an optional FastAPI dependency that returns a :data:`StoryCheck`: given the story
    about to be served, it says whether this reader gets all of it (a paywall), and may record the
    read or start a reading receipt. When it says no, only the first ``preview_blocks`` blocks are
    sent, with ``preview`` true. With an ``access`` check the story responses are private; without
    one they are cacheable for a minute."""
    r = APIRouter(prefix="/public/cms")
    check_dependency = access or _no_check
    zone = ZoneInfo(timezone)  # an unknown name fails at startup, not on a reader's request
    # With a paywall, search only what every reader is sent anyway.
    search_blocks = None if access is None else max(0, preview_blocks)

    def month_range(month: str) -> tuple[datetime, datetime]:
        year, number = int(month[:4]), int(month[5:])
        start = datetime(year, number, 1, tzinfo=zone)
        end = datetime(year + number // 12, number % 12 + 1, 1, tzinfo=zone)
        return start, end

    def browse_cache(resp: Response) -> None:
        resp.headers["Cache-Control"] = "public, max-age=60"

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

    def summary(item: Item, v: Version) -> dict[str, Any]:
        return {
            "id": str(item.id),
            "slug": item.slug,
            "type": item.type,
            "lang": v.lang,
            "title": v.title,
            "summary": v.summary,
            "published_at": item.published_at,
            "reading_seconds": reading_seconds(v.body or []),
            "topics": list(item.topics),
        }

    @r.get("/stories")
    async def stories(
        request: Request,
        response: Response,
        type: Annotated[list[str] | None, Query()] = None,
        topic: Annotated[list[str] | None, Query(max_length=20)] = None,
        q: Annotated[
            str | None,
            Query(
                max_length=200, description="words that must all appear, in the primary language"
            ),
        ] = None,
        month: Annotated[str | None, Query(pattern=_MONTH)] = None,
        limit: Annotated[int, Query(ge=1, le=50)] = 20,
        offset: Annotated[int, Query(ge=0)] = 0,
        s: AsyncSession = Depends(session),
    ) -> PublicStoryPage:
        start, end = month_range(month) if month else (None, None)
        rows, total = await service_factory(s).list_published(
            org_of(request),
            types=type or (),
            topics=topic or (),
            words=unicodedata.normalize("NFC", q or "").split()[:8],
            search_blocks=search_blocks,
            published_from=start,
            published_before=end,
            limit=limit,
            offset=offset,
        )
        browse_cache(response)
        return PublicStoryPage.model_validate(
            {"stories": [summary(i, v) for i, v in rows], "total": total}
        )

    async def story_feed(
        request: Request,
        kind: str,
        topic: list[str] | None,
        lang: str | None,
        limit: int,
        s: AsyncSession,
    ) -> Response:
        cms, org = service_factory(s), org_of(request)
        if lang:
            rows = await cms.list_published_in(org, lang, topics=topic or (), limit=limit)
        else:
            rows, _ = await cms.list_published(org, topics=topic or (), limit=limit)
        name = f"{stories_title}: {', '.join(topic)}" if topic else stories_title
        if lang:
            name = f"{name} ({lang})"
        url = str(request.url).split("?")[0]
        if topic or lang:
            url += "?" + urlencode(
                [("topic", t) for t in topic or ()] + ([("lang", lang)] if lang else [])
            )
        if kind == "atom":
            body, media = feeds.atom(name, base_url, rows, self_url=url, lang=lang), feeds.ATOM_TYPE
        elif kind == "json":
            body, media = (
                feeds.json_feed(name, base_url, rows, self_url=url, lang=lang),
                feeds.JSON_TYPE,
            )
        else:
            body, media = feeds.rss(name, base_url, rows, lang=lang), feeds.RSS_TYPE
        return feeds.conditional(request, body, media, feeds.newest(rows))

    @r.get("/stories.rss", response_class=Response, responses=_RSS)
    async def stories_rss(
        request: Request,
        topic: Annotated[list[str] | None, Query(max_length=20)] = None,
        lang: Annotated[
            str | None, Query(max_length=20, description="only stories published in this language")
        ] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 30,
        s: AsyncSession = Depends(session),
    ) -> Response:
        return await story_feed(request, "rss", topic, lang, limit, s)

    @r.get("/stories.atom", response_class=Response, responses=_ATOM)
    async def stories_atom(
        request: Request,
        topic: Annotated[list[str] | None, Query(max_length=20)] = None,
        lang: Annotated[
            str | None, Query(max_length=20, description="only stories published in this language")
        ] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 30,
        s: AsyncSession = Depends(session),
    ) -> Response:
        return await story_feed(request, "atom", topic, lang, limit, s)

    @r.get("/stories.json", response_class=Response, responses=_JSON_FEED)
    async def stories_json(
        request: Request,
        topic: Annotated[list[str] | None, Query(max_length=20)] = None,
        lang: Annotated[
            str | None, Query(max_length=20, description="only stories published in this language")
        ] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 30,
        s: AsyncSession = Depends(session),
    ) -> Response:
        return await story_feed(request, "json", topic, lang, limit, s)

    @r.get("/stories/{slug}")
    async def story(
        slug: str,
        request: Request,
        response: Response,
        lang: str | None = None,
        s: AsyncSession = Depends(session),
        check: StoryCheck | None = Depends(check_dependency),
    ) -> PublicStory:
        cms, org_id = service_factory(s), org_of(request)
        try:
            item = await cms.by_slug(org_id, slug)
        except LookupError as e:
            raise HTTPException(404, "not found") from e
        if item.state != "published" or item.published_version_id is None or cms.embargoed(item):
            raise HTTPException(404, "not found")
        v = await cms.get_published(org_id, slug, lang) if lang else None
        if v is None:
            v = await cms.get_published(org_id, slug)
        if v is None:
            raise HTTPException(404, "not found")
        out = {
            **summary(item, v),
            "version_id": str(v.id),
            "langs": await cms.published_langs(item),
            "updated_at": v.created_at,
            "author_kind": v.author_kind,
            "disclosures": v.disclosures or [],
            "body": v.body or [],
        }
        decided = None
        if check is not None:
            decided = await check(
                ServedStory(
                    str(item.id),
                    org_id,
                    item.type,
                    str(v.id),
                    v.lang,
                    out["reading_seconds"],
                    item.topics[0] if item.topics else "",
                )
            )
        if decided is not None and not decided.full:
            out["body"], out["preview"] = out["body"][: max(0, preview_blocks)], True
        out["access"] = decided
        response.headers["Cache-Control"] = (
            "public, max-age=60" if access is None else "private, no-store"
        )
        return PublicStory.model_validate(out)

    @r.get("/series/{slug}")
    async def series(
        slug: str,
        request: Request,
        response: Response,
        s: AsyncSession = Depends(session),
    ) -> PublicSeries:
        """A series and its published stories in order; unpublished parts are left out."""
        try:
            x, rows = await service_factory(s).published_series(org_of(request), slug)
        except LookupError as e:
            raise HTTPException(404, "not found") from e
        browse_cache(response)
        return PublicSeries.model_validate(
            {
                "slug": x.slug,
                "title": x.title,
                "description": x.description,
                "stories": [summary(i, v) for i, v in rows],
            }
        )

    @r.get("/stories/{slug}/related")
    async def related(
        slug: str,
        request: Request,
        response: Response,
        limit: Annotated[int, Query(ge=1, le=12)] = 3,
        s: AsyncSession = Depends(session),
    ) -> PublicStoryList:
        cms, org_id = service_factory(s), org_of(request)
        try:
            item = await cms.by_slug(org_id, slug)
        except LookupError as e:
            raise HTTPException(404, "not found") from e
        if item.state != "published" or item.published_version_id is None or cms.embargoed(item):
            raise HTTPException(404, "not found")
        rows = await cms.related(item, limit=limit)
        browse_cache(response)
        return PublicStoryList.model_validate({"stories": [summary(i, v) for i, v in rows]})

    @r.get("/topics")
    async def topics(
        request: Request, response: Response, s: AsyncSession = Depends(session)
    ) -> PublicTopics:
        rows = await service_factory(s).published_topics(org_of(request))
        browse_cache(response)
        return PublicTopics(topics=[TopicCount(topic=t, count=n) for t, n in rows])

    @r.get("/months")
    async def months(
        request: Request,
        response: Response,
        topic: Annotated[list[str] | None, Query(max_length=20)] = None,
        s: AsyncSession = Depends(session),
    ) -> PublicMonths:
        rows = await service_factory(s).published_months(
            org_of(request), timezone=timezone, topics=topic or ()
        )
        browse_cache(response)
        return PublicMonths(months=[MonthCount(month=m, count=n) for m, n in rows])

    @r.get("/corrections")
    async def feed(
        request: Request, response: Response, s: AsyncSession = Depends(session)
    ) -> CorrectionsLog:
        cache(response)
        return CorrectionsLog.model_validate({"corrections": await fetch(request, s, None)})

    @r.get(
        "/corrections.rss",
        response_class=Response,
        responses=_RSS,
    )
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

    @r.get(
        "/items/{slug}/corrections.rss",
        response_class=Response,
        responses=_RSS,
    )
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
