from __future__ import annotations

import copy
import difflib
import json
import logging
import re
import unicodedata
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, case, delete, func, literal_column, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.audit import Actor, record
from tsp.db import rescope_all_orgs, rescope_org

from .checks import CheckContext, CheckRegistry, CheckResult, default_registry
from .embargo import KEY as EMBARGO_KEY
from .embargo import is_embargoed, not_embargoed
from .lifecycle import KINDS, LifecycleConfig, is_refreshable
from .models import (
    CheckResultRow,
    Correction,
    DisclosureTemplate,
    Item,
    Review,
    Series,
    SeriesItem,
    Variant,
    Version,
)
from .templates import Templates
from .tm import TranslationMemory


from .models import CheckResultRow, Correction, DisclosureTemplate, Item, Review, Variant, Version
from .related import Related

log = logging.getLogger(__name__)

SYSTEM = Actor("system", "system")
DEFAULT_DISCLOSURES = {
    "ai_assistance": "Parts of this content were written with the help of AI and reviewed by our editors.",
    "methodology": "How we researched and tested this content is described in our methodology.",
    "conflict": "We have a financial or personal interest related to this content.",
}


# (text, target language, source language) -> (translation, glossary terms it failed to use)
Translator = Callable[[str, str, str], Awaitable[tuple[str, list[str]]]]
_TEXT_FIELDS = ("text", "caption", "alt", "ai_label")


MAX_TOPICS = 10
MAX_TOPIC_LENGTH = 40


def normalize_topic(topic: str) -> str:
    """One spelling for a topic: NFC, lowercase, single spaces."""
    return " ".join(unicodedata.normalize("NFC", topic).casefold().split())


def _search_text(search_blocks: int | None) -> ColumnElement[str]:
    """The words of a story's body as one string; only the first ``search_blocks`` blocks when set.
    Each string is taken as written, not as JSON, so that quotes in the text can be searched for."""
    if search_blocks == 0:
        return literal_column("''")
    blocks = "$" if search_blocks is None else f"$[0 to {int(search_blocks) - 1}]"
    parts = []
    for path in ("text", "items[*]", "caption"):
        found = func.jsonb_path_query_array(
            Version.body, literal_column(f"'{blocks}.**.{path}'::jsonpath")
        )
        value = func.jsonb_array_elements_text(found).table_valued("value").render_derived()
        parts.append(
            select(func.string_agg(value.c.value, " ")).scalar_subquery().correlate(Version)
        )
    return func.concat_ws(" ", *parts)


class CmsError(Exception):
    """A request the item's current state does not allow."""


class PublishBlocked(CmsError):
    def __init__(self, failed: list[tuple[str, CheckResult]]):
        self.failed = failed
        super().__init__("blocked by: " + ", ".join(f"{n} {r.details}" for n, r in failed))


@dataclass
class Diff:
    title: tuple[str, str] | None  # (old, new) when the title changed
    ops: list[tuple[str, list[Any], list[Any]]] = field(
        default_factory=list
    )  # (op, old blocks, new blocks)
    summary: tuple[str, str] | None = None  # (old, new) when the summary changed


def _canon(block: Any) -> str:
    return json.dumps(block, sort_keys=True, ensure_ascii=False)


def _utcnow() -> datetime:
    return datetime.now(UTC)


# ``on_change(session, item, event, info)``: ``event`` is ``published`` (``info``: ``version``, the
# published version's number, and ``correction``, the kind when a published version was replaced,
# else None) or ``unpublished`` (``info`` empty). Called in the change's transaction, in a savepoint.
OnChange = Callable[[AsyncSession, Item, str, dict[str, Any]], Awaitable[None]]


class CmsService:
    """Items, versions, language variants and the publish workflow for one session.

    Flow: ``draft`` -> ``submit`` -> ``in_review`` -> ``approve`` -> ``approved`` -> ``publish`` (or
    ``schedule`` then the ``cms.publish_due`` job). Editing the content of an item in review or
    approved sends it back to ``draft``, so what is published is what was approved. A published item
    keeps serving its published version while a new draft is being worked on.

    The CMS tables have row-level security (migration ``cms_0005``). Every method that takes an
    ``org_id`` scopes the session to it before it queries; the ``publish_due`` and
    ``run_lifecycle`` sweeps see every organization.
    """

    def __init__(
        self,
        session: AsyncSession,
        *,
        checks: CheckRegistry | None = None,
        clock: Callable[[], datetime] = _utcnow,
        allow_self_approval: bool = False,
        lifecycle: LifecycleConfig | None = None,
        notify_review_due: Callable[[AsyncSession, Item, datetime], Awaitable[None]] | None = None,
        on_change: OnChange | None = None,
        glossary: Mapping[str, str] | None = None,
        translation_memory: bool = False,
        templates: Templates | None = None,


        related: Related | None = None,
    ):
        self.glossary = dict(glossary or {})
        self.translation_memory = translation_memory
        self.s = session
        self.checks = checks or default_registry()
        self.now = clock
        self.allow_self_approval = allow_self_approval
        self.lifecycle = lifecycle or LifecycleConfig()
        self.notify_review_due = notify_review_due
        self.on_change = on_change
        self.templates = templates or Templates()


        self.suggester = related

    # -- reading -----------------------------------------------------------------------------------

    async def get(self, org_id: str, item_id: uuid.UUID) -> Item:
        await rescope_org(self.s, org_id)
        item = await self.s.get(Item, item_id)
        if item is None or item.org_id != org_id:
            raise LookupError(f"no item {item_id}")
        return item

    async def by_slug(self, org_id: str, slug: str) -> Item:
        await rescope_org(self.s, org_id)
        item = (
            await self.s.execute(select(Item).where(Item.org_id == org_id, Item.slug == slug))
        ).scalar_one_or_none()
        if item is None:
            raise LookupError(f"no item {slug!r}")
        return item

    async def get_published(
        self, org_id: str, slug: str, lang: str | None = None
    ) -> Version | None:
        """What readers see: the published version, in ``lang`` when that variant is published."""
        item = await self.by_slug(org_id, slug)
        if item.published_version_id is None:
            return None
        if lang and lang != item.primary_lang:
            v = (
                await self.s.execute(
                    select(Version)
                    .join(Variant, Variant.version_id == Version.id)
                    .where(
                        Variant.item_id == item.id,
                        Variant.lang == lang,
                        Variant.state == "published",
                    )
                )
            ).scalar_one_or_none()
            return v
        return await self.s.get(Version, item.published_version_id)

    async def versions(self, org_id: str, item_id: uuid.UUID) -> list[Version]:
        await self.get(org_id, item_id)
        return list(
            (
                await self.s.execute(
                    select(Version).where(Version.item_id == item_id).order_by(Version.number)
                )
            ).scalars()
        )

    async def version(self, org_id: str, item_id: uuid.UUID, version_id: uuid.UUID) -> Version:
        """One version of an item with its full content, for the editor."""
        await self.get(org_id, item_id)
        v = await self.s.get(Version, version_id)
        if v is None or v.item_id != item_id:
            raise LookupError(f"no version {version_id}")
        return v

    async def list_items(
        self,
        org_id: str,
        *,
        states: Sequence[str] = (),
        review_due: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[tuple[Item, Version | None]], int]:
        """The organization's items, newest first, each with its current version (``None`` before
        the first save), and how many match in all. ``states`` narrows the list, e.g.
        ``("in_review",)`` for the review queue. ``review_due`` keeps the published, unfrozen items
        whose review date has passed, the longest overdue first."""
        await rescope_org(self.s, org_id)
        where = [Item.org_id == org_id]
        if states:
            where.append(Item.state.in_(list(states)))
        order: list[Any] = [Item.created_at.desc(), Item.id]
        if review_due:
            where += [
                Item.state == "published",
                Item.lifecycle != "frozen",
                Item.review_due_at.is_not(None),
                Item.review_due_at <= self.now(),
            ]
            order = [Item.review_due_at, Item.id]
        total = (await self.s.execute(select(func.count()).where(*where))).scalar_one()
        rows = (
            await self.s.execute(
                select(Item, Version)
                .outerjoin(Version, Version.id == Item.current_version_id)
                .where(*where)
                .order_by(*order)
                .limit(limit)
                .offset(offset)
            )
        ).all()
        return [(i, v) for i, v in rows], total

    async def list_published(
        self,
        org_id: str,
        *,
        types: Sequence[str] = (),
        topics: Sequence[str] = (),
        words: Sequence[str] = (),
        search_blocks: int | None = None,
        published_from: datetime | None = None,
        published_before: datetime | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[tuple[Item, Version]], int]:
        """What readers can open: published items, newest first, each with its published version
        (in its primary language), and how many there are in all. ``types`` narrows the list, and
        so do ``topics`` (any of them), the publication time, and ``words``: each must appear in
        the title, the summary or the body, ignoring case. ``search_blocks`` limits how many body
        blocks are searched, so that a search tells nothing about text a paywall holds back."""
        await rescope_org(self.s, org_id)
        where = self._published(org_id)
        if types:
            where.append(Item.type.in_(list(types)))
        if topics:
            where.append(Item.topics.overlap([normalize_topic(t) for t in topics]))
        if published_from is not None:
            where.append(Item.published_at >= published_from)
        if published_before is not None:
            where.append(Item.published_at < published_before)
        if words:
            body = _search_text(search_blocks)
            where += [
                or_(
                    Version.title.icontains(w, autoescape=True),
                    Version.summary.icontains(w, autoescape=True),
                    body.icontains(w, autoescape=True),
                )
                for w in words
            ]
        total = (
            await self.s.execute(
                select(func.count())
                .select_from(Item)
                .join(Version, Version.id == Item.published_version_id)
                .where(*where)
            )
        ).scalar_one()
        rows = (
            await self.s.execute(
                select(Item, Version)
                .join(Version, Version.id == Item.published_version_id)
                .where(*where)
                .order_by(Item.published_at.desc().nulls_last(), Item.id)
                .limit(limit)
                .offset(offset)
            )
        ).all()
        return [(i, v) for i, v in rows], total

    async def list_published_in(
        self,
        org_id: str,
        lang: str,
        *,
        topics: Sequence[str] = (),
        limit: int = 30,
    ) -> list[tuple[Item, Version]]:
        """Published stories that readers can open in ``lang``, newest first, each with its
        version in that language: items whose primary language it is, and items with a published
        variant in it."""
        await rescope_org(self.s, org_id)
        where = self._published(org_id)
        if topics:
            where.append(Item.topics.overlap([normalize_topic(t) for t in topics]))
        rows = (
            await self.s.execute(
                select(Item, Version)
                .outerjoin(
                    Variant,
                    (Variant.item_id == Item.id)
                    & (Variant.lang == lang)
                    & (Variant.state == "published"),
                )
                .join(
                    Version,
                    Version.id
                    == case(
                        (Item.primary_lang == lang, Item.published_version_id),
                        else_=Variant.version_id,
                    ),
                )
                .where(*where, or_(Item.primary_lang == lang, Variant.item_id.is_not(None)))
                .order_by(Item.published_at.desc().nulls_last(), Item.id)
                .limit(limit)
            )
        ).all()
        return [(i, v) for i, v in rows]

    def _published(self, org_id: str) -> list[ColumnElement[bool]]:
        return [
            Item.org_id == org_id,
            Item.state == "published",
            Item.published_version_id.is_not(None),
            not_embargoed(self.now()),
        ]

    def embargoed(self, item: Item) -> bool:
        """Whether readers must not see the story yet (see ``set_embargo``)."""
        return is_embargoed(item, self.now())

    async def set_embargo(
        self, org_id: str, item_id: uuid.UUID, until: datetime | None, actor: Actor
    ) -> Item:
        """Hide the story from readers until ``until`` (timezone-aware, any time zone; stored in
        UTC); ``None`` lifts it. It need not be in the future, but an embargo already past does
        nothing. Audited as ``cms.item.embargo``."""
        item = await self.get(org_id, item_id)
        if until is not None and until.tzinfo is None:
            raise CmsError("an embargo needs a timezone-aware time")
        attrs = dict(item.attrs)
        if until is None:
            attrs.pop(EMBARGO_KEY, None)
        else:
            attrs[EMBARGO_KEY] = until.astimezone(UTC).isoformat()
        if attrs != item.attrs:
            item.attrs = attrs
            await self.s.flush()
            await self._audit(item, "embargo", actor, until=attrs.get(EMBARGO_KEY))
        return item

    async def published_topics(self, org_id: str) -> list[tuple[str, int]]:
        """The topics of published items with how many have each, the most used first."""
        await rescope_org(self.s, org_id)
        tagged = (
            select(func.unnest(Item.topics).label("topic"))
            .where(*self._published(org_id))
            .subquery()
        )
        rows = await self.s.execute(
            select(tagged.c.topic, func.count())
            .group_by(tagged.c.topic)
            .order_by(func.count().desc(), tagged.c.topic)
        )
        return [(t, n) for t, n in rows.all()]

    async def published_months(
        self, org_id: str, *, timezone: str = "UTC", topics: Sequence[str] = ()
    ) -> list[tuple[str, int]]:
        """The months (``2026-12``, in ``timezone``) that have published items, newest first,
        with how many each has."""
        await rescope_org(self.s, org_id)
        where = [*self._published(org_id), Item.published_at.is_not(None)]
        if topics:
            where.append(Item.topics.overlap([normalize_topic(t) for t in topics]))
        dated = (
            select(
                func.to_char(func.timezone(timezone, Item.published_at), "YYYY-MM").label("month")
            )
            .where(*where)
            .subquery()
        )
        rows = await self.s.execute(
            select(dated.c.month, func.count())
            .group_by(dated.c.month)
            .order_by(dated.c.month.desc())
        )
        return [(m, n) for m, n in rows.all()]

    async def related(self, item: Item, *, limit: int = 3) -> list[tuple[Item, Version]]:
        """Published items sharing a topic with ``item``: the most shared topics first, then the
        newest."""
        if self.suggester is not None:
            got = await self.suggester.suggest(self.s, item, limit=limit)
            return [(x.item, x.version) for x in got]
        if not item.topics:
            return []
        await rescope_org(self.s, item.org_id)
        shared = sum(
            (case((Item.topics.contains([t]), 1), else_=0) for t in item.topics[1:]),
            start=case((Item.topics.contains([item.topics[0]]), 1), else_=0),
        )
        rows = await self.s.execute(
            select(Item, Version)
            .join(Version, Version.id == Item.published_version_id)
            .where(
                *self._published(item.org_id),
                Item.id != item.id,
                Item.topics.overlap(list(item.topics)),
            )
            .order_by(shared.desc(), Item.published_at.desc().nulls_last(), Item.id)
            .limit(limit)
        )
        return [(i, v) for i, v in rows.all()]

    async def published_langs(self, item: Item) -> list[str]:
        """The languages readers can read ``item`` in: its primary language first."""
        others = sorted(
            lang
            for lang, v in (await self.variants(item.id)).items()
            if v.state == "published" and lang != item.primary_lang
        )
        return [item.primary_lang, *others]

    async def variants(self, item_id: uuid.UUID) -> dict[str, Variant]:
        rows = (await self.s.execute(select(Variant).where(Variant.item_id == item_id))).scalars()
        return {v.lang: v for v in rows}

    # -- writing -----------------------------------------------------------------------------------

    async def create(
        self,
        org_id: str,
        type: str,
        slug: str,
        created_by: str | None = None,
        *,
        primary_lang: str = "en",
        attrs: dict[str, Any] | None = None,
    ) -> Item:
        await rescope_org(self.s, org_id)
        if (
            await self.s.execute(
                select(func.count()).where(Item.org_id == org_id, Item.slug == slug)
            )
        ).scalar_one():
            raise CmsError(f"slug {slug!r} is already used")
        item = Item(
            org_id=org_id,
            type=type,
            slug=slug,
            primary_lang=primary_lang,
            created_by=created_by,
            created_at=self.now(),
            attrs=attrs or {},
        )
        self.s.add(item)
        await self.s.flush()
        return item

    async def start_from_template(
        self,
        org_id: str,
        type: str,
        slug: str,
        created_by: str | None = None,
        *,
        title: str = "",
        lang: str = "en",
    ) -> tuple[Item, Version]:
        """Create an item and save its first version from the type's skeleton, so the editor
        opens it with every block in place. A type with no template starts empty."""
        item = await self.create(org_id, type, slug, created_by, primary_lang=lang)
        v = await self.save_version(
            org_id,
            item.id,
            lang,
            title=title,
            body=self.templates.skeleton(type),
            created_by=created_by,
        )
        return item, v

    async def set_topics(
        self, org_id: str, item_id: uuid.UUID, topics: Sequence[str], actor: Actor
    ) -> Item:
        """Replace the item's topics. They are not versioned, so readers see them at once."""
        item = await self.get(org_id, item_id)
        clean = list(dict.fromkeys(n for t in topics if (n := normalize_topic(t))))
        if len(clean) > MAX_TOPICS:
            raise CmsError(f"an item takes at most {MAX_TOPICS} topics")
        if any(len(t) > MAX_TOPIC_LENGTH for t in clean):
            raise CmsError(f"a topic is at most {MAX_TOPIC_LENGTH} characters")
        if clean != item.topics:
            item.topics = clean
            await self.s.flush()
            await self._audit(item, "topics", actor, topics=clean)
        return item

    async def save_version(
        self,
        org_id: str,
        item_id: uuid.UUID,
        lang: str,
        *,
        title: str,
        body: list[dict[str, Any]],
        author_kind: str = "human",
        created_by: str | None = None,
        summary: str = "",
        disclosures: list[dict[str, Any]] | None = None,
        ai_run_id: uuid.UUID | None = None,
        change_note: str = "",
    ) -> Version:
        """Store a new version (a copy, never an edit) and make it the latest in ``lang``."""
        item = await self.get(org_id, item_id)
        if author_kind not in ("human", "ai", "mixed"):
            raise CmsError("author_kind must be human, ai or mixed")
        number = (
            await self.s.execute(
                select(func.coalesce(func.max(Version.number), 0)).where(Version.item_id == item_id)
            )
        ).scalar_one() + 1
        v = Version(
            item_id=item_id,
            number=number,
            lang=lang,
            title=title,
            body=body,
            summary=summary,
            disclosures=disclosures or [],
            author_kind=author_kind,
            ai_run_id=ai_run_id,
            created_by=created_by,
            change_note=change_note,
        )
        self.s.add(v)
        await self.s.flush()
        await self.s.execute(
            insert(Variant)
            .values(item_id=item_id, lang=lang, version_id=v.id, state="draft")
            .on_conflict_do_update(
                index_elements=["item_id", "lang"], set_={"version_id": v.id, "state": "draft"}
            )
        )
        item.current_version_id = v.id if lang == item.primary_lang else item.current_version_id
        if item.current_version_id is None:
            item.current_version_id = v.id
        if item.state in ("in_review", "approved", "scheduled"):
            item.state, item.publish_at = "draft", None  # approval covered the old content
            self._drop_pending_correction(item)  # and the note described it
        await self.s.flush()
        return v

    async def restore_version(
        self, org_id: str, item_id: uuid.UUID, version_id: uuid.UUID, actor: Actor
    ) -> Version:
        """Copy an older version into a new draft version in its language. History is never
        rewritten: the old version stays, the new one says where it came from, and the item goes
        back to draft if it was in review, approved or scheduled (as for any new version). What is
        published stays published until the new version is. A copy keeps the old version's author
        kind, so restoring an AI-written text keeps its disclosure duty."""
        old = await self.version(org_id, item_id, version_id)
        v = await self.save_version(
            org_id,
            item_id,
            old.lang,
            title=old.title,
            body=copy.deepcopy(old.body),
            author_kind=old.author_kind,
            created_by=actor.sub,
            summary=old.summary,
            disclosures=copy.deepcopy(old.disclosures),
            ai_run_id=old.ai_run_id,
            change_note=f"Restored version {old.number}",
        )
        await self._audit(
            await self.get(org_id, item_id),
            "restore",
            actor,
            restored=old.number,
            version=v.number,
        )
        return v

    async def mark_variant_ready(
        self, org_id: str, item_id: uuid.UUID, lang: str, actor: Actor | None = None
    ) -> Variant:
        """Say the latest version in ``lang`` is ready to ship. A variant that is already ready or
        published is left as it is. With ``actor`` the change is audited."""
        item = await self.get(org_id, item_id)
        var = (await self.variants(item.id)).get(lang)
        if var is None:
            raise CmsError(f"no {lang!r} variant")
        if var.state == "draft":
            var.state = "ready"
            if actor is not None:
                await self._audit(
                    item, "variant_ready", actor, lang=lang, version=str(var.version_id)
                )
        await self.s.flush()
        return var

    async def draft_translation(
        self,
        org_id: str,
        item_id: uuid.UUID,
        lang: str,
        translate: Translator,
        *,
        actor: Actor | None = None,
    ) -> tuple[Version, list[str]]:
        """Machine-translate the latest primary-language version into ``lang`` and save it as a
        draft there, marked ``author_kind="ai"`` with an AI disclosure in that language. Returns
        the new version and the glossary terms the translation missed. An editor still marks the
        variant ready, so ``AllVariantsReady`` keeps a person in the loop."""
        item = await self.get(org_id, item_id)
        if lang == item.primary_lang:
            raise CmsError(f"{lang!r} is the item's primary language")
        source = (await self.variants(item.id)).get(item.primary_lang)
        if source is None:
            raise CmsError("the primary language has no version to translate")
        src = await self.s.get(Version, source.version_id)
        assert src is not None
        missed: list[str] = []
        if self.translation_memory:
            memory = TranslationMemory(self.s, org_id, self.glossary)
            translate = memory.wrap(translate)

        async def tr(text: str) -> str:
            if not text.strip():
                return text
            out, miss = await translate(text, lang, item.primary_lang)
            missed.extend(m for m in miss if m not in missed)
            return out

        body: list[dict[str, Any]] = []
        for block in src.body:
            new = dict(block)
            for key in _TEXT_FIELDS:
                if isinstance(block.get(key), str):
                    new[key] = await tr(block[key])
            if isinstance(block.get("items"), list):
                new["items"] = [await tr(x) if isinstance(x, str) else x for x in block["items"]]
            body.append(new)
        disclosures: list[dict[str, Any]] = []
        for d in src.disclosures:
            kind = str(d.get("type", ""))
            if kind == "ai_assistance":
                continue
            try:
                disclosures.append(await self.disclosure(org_id, kind, lang))
            except CmsError:  # a type of your own: its text is translated with the rest
                disclosures.append({**d, "text": await tr(str(d.get("text", "")))})
        disclosures.append(await self.disclosure(org_id, "ai_assistance", lang))
        note = f"Machine translation of version {src.number} ({item.primary_lang})"
        if missed:
            note += "; glossary terms not used: " + ", ".join(missed)
        v = await self.save_version(
            org_id,
            item_id,
            lang,
            title=await tr(src.title),
            body=body,
            summary=await tr(src.summary),
            disclosures=disclosures,
            author_kind="ai",
            created_by=actor.sub if actor else None,
            change_note=note,
        )
        if actor is not None:
            await self._audit(
                item, "variant_translated", actor, lang=lang, version=str(v.id), source=str(src.id)
            )
        return v, missed

    async def translate_missing(
        self,
        languages: Sequence[str],
        translate: Translator,
        *,
        limit: int = 10,
        settle: timedelta = timedelta(minutes=30),
        system: Actor = SYSTEM,
    ) -> list[tuple[uuid.UUID, str]]:
        """Draft the ``languages`` that items are missing, across every organization, with
        ``draft_translation``; returns the ``(item id, language)`` pairs drafted.

        Only drafts and published items are picked: a new version would send an item in review,
        approved or scheduled back to draft. An item whose primary text was saved less than
        ``settle`` ago is still being written and waits. Frozen and unpublished items are left
        alone (``is_refreshable``). At most ``limit`` languages are drafted per call, oldest item
        first, so the model spend per run stays bounded. A translation that fails is logged and
        skipped. The drafts stay drafts until an editor marks them ready."""
        wanted = list(dict.fromkeys(languages))
        if not wanted or limit <= 0:
            return []
        await rescope_all_orgs(self.s)
        cutoff = self.now() - settle
        rows = (
            await self.s.execute(
                select(Item, Version.created_at)
                .join(Version, Version.id == Item.current_version_id)
                .where(Item.state.in_(("draft", "published")), Item.lifecycle != "frozen")
                .order_by(Item.created_at, Item.id)
            )
        ).all()
        done: list[tuple[uuid.UUID, str]] = []
        for item, saved_at in rows:
            if len(done) >= limit:
                break
            if saved_at > cutoff or (item.state == "published" and not is_refreshable(item)):
                continue
            await rescope_all_orgs(self.s)  # drafting scopes the session to one organization
            have = await self.variants(item.id)
            if item.primary_lang not in have:
                continue
            for lang in wanted:
                if len(done) >= limit:
                    break
                if lang == item.primary_lang or lang in have:
                    continue
                try:
                    async with self.s.begin_nested():
                        await self.draft_translation(
                            item.org_id, item.id, lang, translate, actor=system
                        )
                except Exception:
                    log.exception("could not draft %s for CMS item %s", lang, item.id)
                    continue
                done.append((item.id, lang))
        await rescope_all_orgs(self.s)
        return done

    async def set_disclosure_template(self, org_id: str, type: str, lang: str, text: str) -> None:
        await rescope_org(self.s, org_id)
        await self.s.execute(
            insert(DisclosureTemplate)
            .values(org_id=org_id, type=type, lang=lang, text=text)
            .on_conflict_do_update(index_elements=["org_id", "type", "lang"], set_={"text": text})
        )

    async def disclosure(self, org_id: str, type: str, lang: str) -> dict[str, str]:
        """A disclosure block with the organization's wording for ``lang`` (else its wording for the
        base language, else the built-in English text)."""
        await rescope_org(self.s, org_id)
        for candidate in (lang, lang.split("-")[0], "en"):
            row = await self.s.get(DisclosureTemplate, (org_id, type, candidate))
            if row:
                return {"type": type, "text": row.text}
        if type not in DEFAULT_DISCLOSURES:
            raise CmsError(f"unknown disclosure type {type!r}")
        return {"type": type, "text": DEFAULT_DISCLOSURES[type]}

    # -- workflow ----------------------------------------------------------------------------------

    async def _audit(self, item: Item, action: str, actor: Actor, **meta: Any) -> None:
        await record(
            self.s, f"cms.item.{action}", actor=actor, target=("cms_item", str(item.id)),
            org_id=item.org_id, slug=item.slug, **meta,
        )  # fmt: skip

    def _need(self, item: Item, *states: str) -> None:
        if item.state not in states:
            raise CmsError(f"item is {item.state}; this needs {' or '.join(states)}")

    async def submit(self, org_id: str, item_id: uuid.UUID, actor: Actor) -> Item:
        item = await self.get(org_id, item_id)
        if item.current_version_id is None:
            raise CmsError("save a version first")
        if item.state == "published" and item.current_version_id == item.published_version_id:
            raise CmsError("nothing to review: the current version is already published")
        self._need(item, "draft", "published", "unpublished")
        current = await self.s.get(Version, item.current_version_id)
        problems = self.templates.problems(item.type, current.body or []) if current else []
        if problems:
            raise CmsError(f"the {item.type} template is not met: " + "; ".join(problems))
        item.state = "in_review"
        await self._audit(item, "submit", actor, version=str(item.current_version_id))
        return item

    async def approve(self, org_id: str, item_id: uuid.UUID, reviewer: Actor) -> Item:
        item = await self.get(org_id, item_id)
        self._need(item, "in_review")
        v = await self.s.get(Version, item.current_version_id)
        if v and not self.allow_self_approval and v.created_by and v.created_by == reviewer.sub:
            raise CmsError("a version cannot be approved by the person who wrote it")
        item.state = "approved"
        await self._audit(item, "approve", reviewer, version=str(item.current_version_id))
        return item

    async def request_changes(
        self, org_id: str, item_id: uuid.UUID, reviewer: Actor, note: str
    ) -> Item:
        item = await self.get(org_id, item_id)
        self._need(item, "in_review")
        item.state = "draft"
        await self._audit(item, "request_changes", reviewer, note=note)
        return item

    async def schedule(
        self,
        org_id: str,
        item_id: uuid.UUID,
        at: datetime,
        actor: Actor,
        *,
        kind: str | None = None,
        public_note: str | None = None,
        internal_note: str = "",
    ) -> Item:
        item = await self.get(org_id, item_id)
        self._need(item, "approved")
        if (
            item.published_version_id is not None
        ):  # a republish: the log entry is decided now, applied then
            self._check_correction(kind, public_note)
            item.attrs = {
                **item.attrs,
                "pending_correction": {
                    "kind": kind, "public_note": public_note, "internal_note": internal_note,
                },
            }  # fmt: skip
        if at.tzinfo is None:
            raise CmsError("schedule needs a timezone-aware time")
        item.state, item.publish_at = "scheduled", at
        await self._audit(item, "schedule", actor, at=at.isoformat())
        return item

    async def unschedule(self, org_id: str, item_id: uuid.UUID, actor: Actor) -> Item:
        """Take a scheduled item off the schedule: it is approved again, with no time and no
        pending correction note, and can be published or scheduled anew."""
        item = await self.get(org_id, item_id)
        self._need(item, "scheduled")
        at, item.state, item.publish_at = item.publish_at, "approved", None
        self._drop_pending_correction(item)
        await self._audit(item, "unschedule", actor, was=at.isoformat() if at else None)
        return item

    async def run_checks(self, item: Item, version: Version) -> list[tuple[bool, str, CheckResult]]:
        """Run every check for the item's type and store the results. Returns ``(blocking, name, result)``."""
        await rescope_org(self.s, item.org_id)
        variants = {lang: v.state for lang, v in (await self.variants(item.id)).items()}
        ctx = CheckContext(self.s, variants)
        out: list[tuple[bool, str, CheckResult]] = []
        for check in self.checks.for_type(item.type):
            res = await check.run(ctx, item, version)
            self.s.add(
                CheckResultRow(
                    version_id=version.id, check=check.name, passed=res.passed,
                    blocking=check.blocking, details=res.details,
                )
            )  # fmt: skip
            out.append((check.blocking, check.name, res))
        await self.s.flush()
        return out

    @staticmethod
    def _drop_pending_correction(item: Item) -> None:
        """Forget the corrections-log entry written for a scheduled republish."""
        if "pending_correction" in item.attrs:
            item.attrs = {k: v for k, v in item.attrs.items() if k != "pending_correction"}

    @staticmethod
    def _check_correction(kind: str | None, public_note: str | None) -> None:
        if kind not in KINDS:
            raise CmsError(
                f"publishing a new version of a published item needs a kind: one of {', '.join(KINDS)}"
            )
        if not (public_note or "").strip():
            raise CmsError("publishing a new version of a published item needs a public note")

    async def publish(
        self,
        org_id: str,
        item_id: uuid.UUID,
        actor: Actor,
        *,
        kind: str | None = None,
        public_note: str | None = None,
        internal_note: str = "",
        complaint_id: uuid.UUID | None = None,
    ) -> Item:
        """Run the checks and make the approved version live. A failed blocking check raises
        :class:`PublishBlocked` and leaves the item as it was. Replacing a version that is already
        published needs a ``kind`` and a ``public_note``, which go into the item's public corrections
        log (a scheduled republish carries them from ``schedule``)."""
        item = await self.get(org_id, item_id)
        self._need(item, "approved", "scheduled")
        previous = item.published_version_id
        if previous is not None:
            pending = item.attrs.get("pending_correction") or {}
            kind = kind or pending.get("kind")
            public_note = public_note or pending.get("public_note")
            internal_note = internal_note or pending.get("internal_note", "")
            self._check_correction(kind, public_note)
        version = await self.s.get(Version, item.current_version_id)
        if version is None:
            raise CmsError("no version to publish")
        results = await self.run_checks(item, version)
        failed = [(n, r) for blocking, n, r in results if blocking and not r.passed]
        if failed:
            raise PublishBlocked(failed)
        for var in (await self.variants(item.id)).values():
            var.state = "published"
        item.state, item.publish_at = "published", None
        item.published_version_id = version.id
        # A correction to a live story keeps its date: feeds, archives, sitemaps and the weekly
        # digest would otherwise take it for news. ``published_at`` of a new publication is now.
        if previous is None or item.published_at is None:
            item.published_at = self.now()
        if previous is not None and previous != version.id:
            self.s.add(
                Correction(
                    org_id=item.org_id, item_id=item.id, version_from=previous, version_to=version.id,
                    kind=kind, public_note=(public_note or "").strip(), internal_note=internal_note,
                    complaint_id=complaint_id, created_by=actor.sub, created_at=self.now(),
                )
            )  # fmt: skip
            self._drop_pending_correction(item)
        if item.lifecycle != "frozen":  # a correction to a frozen item does not restart reviews
            item.review_due_at = self.lifecycle.review_due(item.type, self.now())
        warnings = [n for blocking, n, r in results if not blocking and not r.passed]
        await self._audit(
            item,
            "publish",
            actor,
            version=str(version.id),
            number=version.number,
            warnings=warnings,
        )
        replaced = previous is not None and previous != version.id
        await self._changed(
            item, "published", {"version": version.number, "correction": kind if replaced else None}
        )
        return item

    async def _changed(self, item: Item, event: str, info: dict[str, Any]) -> None:
        """Run ``on_change``; a failure is logged and never undoes the change."""
        if self.on_change is None:
            return
        try:
            async with self.s.begin_nested():
                await self.on_change(self.s, item, event, info)
        except Exception:
            log.exception("on_change %s failed for item %s", event, item.id)
        await rescope_org(self.s, item.org_id)

    async def unpublish(self, org_id: str, item_id: uuid.UUID, reason: str, actor: Actor) -> Item:
        item = await self.get(org_id, item_id)
        if item.published_version_id is None:
            raise CmsError("item is not published")
        if not reason.strip():
            raise CmsError("unpublishing needs a reason")
        for var in (await self.variants(item.id)).values():
            if var.state == "published":
                var.state = "ready"
        item.state, item.published_version_id, item.publish_at = "unpublished", None, None
        item.review_due_at = None
        self._drop_pending_correction(item)
        await self._audit(item, "unpublish", actor, reason=reason)
        await self._changed(item, "unpublished", {})
        return item

    async def publish_due(self, system: Actor = SYSTEM) -> list[uuid.UUID]:
        """Publish scheduled items whose time has come. An item that fails its checks goes back to
        ``approved`` (with an audit entry) so it is not retried every minute. One that raises (a
        check that cannot reach its service, say) stays scheduled and is tried again, without
        holding back the others. Returns published ids."""
        await rescope_all_orgs(self.s)
        due = (
            (
                await self.s.execute(
                    select(Item)
                    .where(Item.state == "scheduled", Item.publish_at <= self.now())
                    .order_by(Item.publish_at)
                    .with_for_update(skip_locked=True)
                )
            )
            .scalars()
            .all()
        )
        done: list[uuid.UUID] = []
        for item, item_id, org_id in [(i, i.id, i.org_id) for i in due]:
            # Back to every organization: publishing scopes to the item's own, and a blocked publish
            # rolls back to the scope set here before the item is put back to approved.
            await rescope_all_orgs(self.s)
            try:
                async with self.s.begin_nested():
                    await self.publish(org_id, item_id, system)
                done.append(item_id)
            except PublishBlocked as e:
                item.state, item.publish_at = "approved", None
                await self._audit(item, "publish_blocked", system, checks=[n for n, _ in e.failed])
            except Exception:
                log.exception("scheduled item %s did not publish; it stays scheduled", item_id)
        return done

    # -- comparing ---------------------------------------------------------------------------------

    async def diff(
        self,
        org_id: str,
        a_id: uuid.UUID,
        b_id: uuid.UUID,
        *,
        item_id: uuid.UUID | None = None,
    ) -> Diff:
        """What changed from version ``a`` to ``b``: title, summary and body blocks. With
        ``item_id`` both versions must be of that item."""
        await rescope_org(self.s, org_id)
        a, b = await self.s.get(Version, a_id), await self.s.get(Version, b_id)
        if a is None or b is None or (item_id is not None and {a.item_id, b.item_id} != {item_id}):
            raise LookupError("no such version")
        for v in (a, b):
            await self.get(org_id, v.item_id)  # both must belong to the organization
        ops: list[tuple[str, list[Any], list[Any]]] = [
            (tag, a.body[i1:i2], b.body[j1:j2])
            for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(
                a=[_canon(x) for x in a.body], b=[_canon(x) for x in b.body], autojunk=False
            ).get_opcodes()
            if tag != "equal"
        ]
        return Diff(
            (a.title, b.title) if a.title != b.title else None,
            ops,
            (a.summary, b.summary) if a.summary != b.summary else None,
        )

    # -- corrections log ---------------------------------------------------------------------------

    async def corrections(
        self, org_id: str, slug: str | None = None, *, limit: int = 100
    ) -> list[dict[str, Any]]:
        """The public log, newest first: only entries of published items, never the internal note."""
        await rescope_org(self.s, org_id)
        q = (
            select(Correction, Item.slug, Item.type, Version.title)
            .join(Item, Item.id == Correction.item_id)
            .join(Version, Version.id == Item.published_version_id)
            .where(
                Correction.org_id == org_id,
                Item.state == "published",
                not_embargoed(self.now()),
            )
            .order_by(Correction.created_at.desc(), Correction.seq.desc())
            .limit(max(1, min(limit, 500)))
        )
        if slug is not None:
            q = q.where(Item.slug == slug)
        return [
            {
                "id": str(c.id),
                "slug": sl,
                "type": ty,
                "title": title,
                "kind": c.kind,
                "note": c.public_note,
                "at": c.created_at,
                "from_version": str(c.version_from) if c.version_from else None,
                "to_version": str(c.version_to) if c.version_to else None,
            }  # fmt: skip
            for c, sl, ty, title in (await self.s.execute(q)).all()
        ]

    async def add_note(
        self,
        org_id: str,
        item_id: uuid.UUID,
        kind: str,
        public_note: str,
        actor: Actor,
        *,
        internal_note: str = "",
        complaint_id: uuid.UUID | None = None,
    ) -> Correction:
        """A log entry without a new version (a clarification, or the outcome of a complaint)."""
        item = await self.get(org_id, item_id)
        if item.state != "published":
            raise CmsError("only published items have a public log")
        self._check_correction(kind, public_note)
        c = Correction(
            org_id=org_id, item_id=item.id, version_from=item.published_version_id,
            version_to=item.published_version_id, kind=kind, public_note=public_note.strip(),
            internal_note=internal_note, complaint_id=complaint_id, created_by=actor.sub, created_at=self.now(),
        )  # fmt: skip
        self.s.add(c)
        await self.s.flush()
        await self._audit(item, "note", actor, kind=kind)
        return c

    # -- review cadence ----------------------------------------------------------------------------

    def _note_lang(self, item: Item) -> str:
        return item.primary_lang

    async def _freeze(self, item: Item, reason: str, actor: Actor) -> None:
        at = self.now()
        item.lifecycle, item.frozen_at, item.frozen_reason, item.review_due_at = (
            "frozen",
            at,
            reason,
            None,
        )
        self.s.add(
            Correction(
                org_id=item.org_id, item_id=item.id, version_from=item.published_version_id,
                version_to=item.published_version_id, kind="update",
                public_note=self.lifecycle.freeze_note(self._note_lang(item), at),
                internal_note=f"frozen: {reason}", created_by=actor.sub, created_at=self.now(),
            )
        )  # fmt: skip
        await self._audit(item, "freeze", actor, reason=reason)

    async def _open_review(self, item_id: uuid.UUID) -> Review | None:
        return (
            await self.s.execute(
                select(Review).where(Review.item_id == item_id, Review.decided_at.is_(None))
            )
        ).scalar_one_or_none()

    async def run_lifecycle(self, system: Actor = SYSTEM) -> dict[str, list[uuid.UUID]]:
        """The daily job. Items whose review is due get an open review and their editors are told
        (once); an open review nobody decided within the grace period freezes its item. Safe to run
        twice in a day. Returns the ids notified and the ids frozen."""
        now = self.now()
        notified: list[uuid.UUID] = []
        frozen: list[uuid.UUID] = []
        await rescope_all_orgs(self.s)
        due = (
            (
                await self.s.execute(
                    select(Item)
                    .where(
                        Item.state == "published",
                        Item.lifecycle != "frozen",
                        Item.review_due_at <= now,
                    )
                    .order_by(Item.review_due_at)
                    .with_for_update(skip_locked=True)
                )
            )
            .scalars()
            .all()
        )
        for item in due:
            await rescope_all_orgs(self.s)  # in case the notify hook moved the scope
            review = await self._open_review(item.id)
            if review is None:
                review = Review(item_id=item.id, due_at=item.review_due_at)
                self.s.add(review)
            if review.notified_at is None:
                review.notified_at = now
                if self.notify_review_due:
                    await self.notify_review_due(
                        self.s, item, self.lifecycle.freeze_deadline(item.type, review.due_at)
                    )
                await self._audit(item, "review_due", system, due_at=review.due_at.isoformat())
                notified.append(item.id)
            if now >= self.lifecycle.freeze_deadline(item.type, review.due_at):
                review.decided_at, review.decision, review.decided_by = now, "frozen", system.sub
                await self._freeze(item, "auto", system)
                frozen.append(item.id)
        await self.s.flush()
        return {"notified": notified, "frozen": frozen}

    async def decide_review(
        self, org_id: str, item_id: uuid.UUID, decision: str, actor: Actor, reason: str = ""
    ) -> Item:
        """An editor's call on a published item: ``living`` (reviewed, starts a new cycle) or ``frozen``
        (no longer updated; a public note says so)."""
        if decision not in ("living", "frozen"):
            raise CmsError("decision must be living or frozen")
        item = await self.get(org_id, item_id)
        if item.state != "published":
            raise CmsError("only published items are reviewed")
        if item.lifecycle == "frozen":
            raise CmsError("the item is already frozen; unfreeze it first")
        now = self.now()
        review = await self._open_review(item.id)
        if review is None:
            review = Review(item_id=item.id, due_at=item.review_due_at or now)
            self.s.add(review)
        review.decided_at, review.decision, review.decided_by = now, decision, actor.sub
        if decision == "living":
            item.lifecycle = "living"
            item.review_due_at = self.lifecycle.review_due(item.type, now)
            await self._audit(item, "review_living", actor, reason=reason)
        else:
            await self._freeze(item, reason or "editor decision", actor)
        await self.s.flush()
        return item

    async def unfreeze(self, org_id: str, item_id: uuid.UUID, actor: Actor, reason: str) -> Item:
        item = await self.get(org_id, item_id)
        if item.lifecycle != "frozen":
            raise CmsError("the item is not frozen")
        if not reason.strip():
            raise CmsError("unfreezing needs a reason")
        item.lifecycle, item.frozen_at, item.frozen_reason = "living", None, None
        item.review_due_at = self.lifecycle.review_due(item.type, self.now())
        await self._audit(item, "unfreeze", actor, reason=reason)
        return item

    # -- series ------------------------------------------------------------------------------

    async def create_series(
        self, org_id: str, slug: str, title: str, actor: Actor, description: str = ""
    ) -> Series:
        """A named, ordered group of stories. ``slug`` is unique in the organization."""
        await rescope_org(self.s, org_id)
        if not re.fullmatch(r"[\w-]{1,100}", slug):
            raise CmsError("a series slug is letters, digits, - and _, at most 100 characters")
        if not title.strip():
            raise CmsError("a series needs a title")
        if (
            await self.s.execute(
                select(func.count()).where(Series.org_id == org_id, Series.slug == slug)
            )
        ).scalar_one():
            raise CmsError(f"series slug {slug!r} is already used")
        series = Series(org_id=org_id, slug=slug, title=title.strip(), description=description)
        self.s.add(series)
        await self.s.flush()
        await record(
            self.s, "cms.series.create", actor=actor, target=("cms_series", str(series.id)),
            org_id=org_id, slug=slug,
        )  # fmt: skip
        return series

    async def list_series(self, org_id: str) -> list[tuple[Series, int]]:
        """Every series with how many stories it holds, by title."""
        await rescope_org(self.s, org_id)
        rows = await self.s.execute(
            select(Series, func.count(SeriesItem.item_id))
            .outerjoin(SeriesItem, SeriesItem.series_id == Series.id)
            .where(Series.org_id == org_id)
            .group_by(Series.id)
            .order_by(Series.title, Series.id)
        )
        return [(s, n) for s, n in rows.all()]

    async def _series(self, org_id: str, series_id: uuid.UUID) -> Series:
        await rescope_org(self.s, org_id)
        series = await self.s.get(Series, series_id)
        if series is None or series.org_id != org_id:
            raise LookupError(f"no series {series_id}")
        return series

    async def set_series_items(
        self, org_id: str, series_id: uuid.UUID, item_ids: Sequence[uuid.UUID], actor: Actor
    ) -> list[uuid.UUID]:
        """Replace the series' stories and their order. An item belongs to at most one series, so
        one already in another is refused; drop it there first. Items named twice or of another
        organization are refused."""
        series = await self._series(org_id, series_id)
        ids = list(item_ids)
        if len(set(ids)) != len(ids):
            raise CmsError("a story can be in a series once")
        if ids:
            found = set(
                (
                    await self.s.execute(
                        select(Item.id).where(Item.org_id == org_id, Item.id.in_(ids))
                    )
                ).scalars()
            )
            if found != set(ids):
                raise LookupError("a story in the list does not exist")
            elsewhere = (
                (
                    await self.s.execute(
                        select(Item.slug)
                        .join(SeriesItem, SeriesItem.item_id == Item.id)
                        .where(SeriesItem.item_id.in_(ids), SeriesItem.series_id != series_id)
                    )
                )
                .scalars()
                .all()
            )
            if elsewhere:
                raise CmsError(f"already in another series: {', '.join(sorted(elsewhere))}")
        await self.s.execute(delete(SeriesItem).where(SeriesItem.series_id == series_id))
        self.s.add_all(
            SeriesItem(series_id=series_id, item_id=i, position=n) for n, i in enumerate(ids)
        )
        await self.s.flush()
        await record(
            self.s, "cms.series.items", actor=actor, target=("cms_series", str(series_id)),
            org_id=org_id, slug=series.slug, count=len(ids),
        )  # fmt: skip
        return ids

    async def series_items(self, org_id: str, series_id: uuid.UUID) -> list[Item]:
        """The series' stories in order, drafts included (for the editor)."""
        await self._series(org_id, series_id)
        rows = await self.s.execute(
            select(Item)
            .join(SeriesItem, SeriesItem.item_id == Item.id)
            .where(SeriesItem.series_id == series_id)
            .order_by(SeriesItem.position)
        )
        return list(rows.scalars())

    async def published_series(
        self, org_id: str, slug: str
    ) -> tuple[Series, list[tuple[Item, Version]]]:
        """A series with only its published stories, in the series' order; ``LookupError`` if
        there is no such series."""
        await rescope_org(self.s, org_id)
        series = (
            await self.s.execute(select(Series).where(Series.org_id == org_id, Series.slug == slug))
        ).scalar_one_or_none()
        if series is None:
            raise LookupError(f"no series {slug!r}")
        rows = await self.s.execute(
            select(Item, Version)
            .join(SeriesItem, SeriesItem.item_id == Item.id)
            .join(Version, Version.id == Item.published_version_id)
            .where(SeriesItem.series_id == series.id, *self._published(org_id))
            .order_by(SeriesItem.position)
        )
        return series, [(i, v) for i, v in rows.all()]

    async def series_of(self, item: Item) -> tuple[Series, int] | None:
        """The series a story is in and its place in it (from 1, counting every story in the
        series), if any."""
        await rescope_org(self.s, item.org_id)
        row = (
            await self.s.execute(
                select(Series, SeriesItem.position)
                .join(SeriesItem, SeriesItem.series_id == Series.id)
                .where(SeriesItem.item_id == item.id)
            )
        ).first()
        return (row[0], row[1] + 1) if row else None
