"""Wire the editorial backend into the app: settings, staff roles, reminders and the complaints desk."""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from fastapi import Depends, Header, HTTPException, Request, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.accounts import Accounts, User
from tsp.ai import translate as ai_translate
from tsp.cms import (
    CmsService,
    ComplaintsConfig,
    ComplaintsDesk,
    Level,
    LifecycleConfig,
    Principal,
    ServedStory,
    StoryAccess,
    StoryCheck,
    Templates,
    Translator,
    WindowRules,
    default_registry,
    load_templates,
)
from tsp.cms.models import Complaint, Item
from tsp.engage import Receipts
from tsp.notify import Notifier
from tsp.paywall import COOKIE, Paywall, visitor_from_request
from tsp.paywall import Item as PaywallItem
from tsp.paywall.meter import MAX_AGE_S

log = logging.getLogger("tsp_api.cms")

HEADLINES = {
    "received": "new complaint",
    "warn_ack": "acknowledgement due soon",
    "warn_resolve": "resolution due soon",
    "escalated": "escalated",
    "breach": "overdue at the last level",
}


@dataclass
class CmsSettings:
    public_org: str | None = None  # the organization whose corrections and complaints are public
    editors: list[str] = field(
        default_factory=list
    )  # who gets review reminders and complaint notices
    lifecycle: LifecycleConfig = field(default_factory=LifecycleConfig)
    timezone: str = "UTC"  # the months of the public archive
    complaints: ComplaintsConfig = field(default_factory=ComplaintsConfig)
    translation_memory: bool = False  # reuse approved segment translations across stories
    templates: Templates = field(default_factory=Templates)  # story templates by type


def _levels(spec: str) -> tuple[Level, ...]:
    """``desk:30,chief:15,ombudsman:15`` -> handlers with their resolve days."""
    out = []
    for part in filter(None, (p.strip() for p in spec.split(","))):
        handler, _, days = part.partition(":")
        out.append(Level(handler.strip(), int(days) if days else 30))
    return tuple(out)


def _with_appeals(categories: tuple[str, ...]) -> tuple[str, ...]:
    """Rejected takes are appealed as complaints of this category (see tsp.engage)."""
    return categories if "moderation_appeal" in categories else (*categories, "moderation_appeal")


def _templates(path: str | None) -> Templates:
    """``CMS_TEMPLATES_FILE``: a JSON file of story templates (see ``tsp.cms.load_templates``)."""
    if not path:
        return Templates()
    import json

    with open(path, encoding="utf-8") as f:
        return load_templates(json.load(f))


def cms_settings(env: Mapping[str, str] | None = None) -> CmsSettings:
    """Everything is optional; the defaults are neutral. Set the real deadlines your rules require."""
    e = os.environ if env is None else env
    lifecycle = LifecycleConfig(
        review_after_days=int(e.get("CMS_REVIEW_AFTER_DAYS", "30")),
        auto_freeze_after_days=int(e.get("CMS_AUTO_FREEZE_AFTER_DAYS", "7")),
    )
    base = ComplaintsConfig()
    complaints = ComplaintsConfig(
        ack_hours=int(e.get("CMS_COMPLAINT_ACK_HOURS", str(base.ack_hours))),
        warn_ack_hours=base.warn_ack_hours,
        warn_resolve_days=base.warn_resolve_days,
        levels=_levels(e["CMS_COMPLAINT_LEVELS"]) if e.get("CMS_COMPLAINT_LEVELS") else base.levels,
        categories=_with_appeals(
            tuple(c.strip() for c in e["CMS_COMPLAINT_CATEGORIES"].split(",") if c.strip())
            if e.get("CMS_COMPLAINT_CATEGORIES")
            else base.categories
        ),
        timezone=e.get("CMS_TIMEZONE") or "UTC",
    )
    return CmsSettings(
        public_org=e.get("CMS_PUBLIC_ORG") or None,
        editors=[x.strip() for x in e.get("CMS_EDITOR_EMAILS", "").split(",") if x.strip()],
        lifecycle=lifecycle,
        timezone=e.get("CMS_TIMEZONE") or "UTC",
        complaints=complaints,
        translation_memory=e.get("CMS_TRANSLATION_MEMORY", "0") == "1",
        templates=_templates(e.get("CMS_TEMPLATES_FILE")),
    )


class Cms:
    """The pieces the app mounts, built once from settings and the notifier.

    Review reminders and complaint notices are emailed to ``settings.editors``. With ``push`` (the
    ``send`` that ``tsp.notify.push_to_user`` returns) they are also pushed to the devices of the
    accounts with those addresses; a failed push is logged and never stops the email or the
    complaint. With ``webhooks`` (``tsp.notify.Webhooks``) publishing and unpublishing send
    ``story.published`` and ``story.unpublished`` to the organization's endpoints."""

    def __init__(
        self, settings: CmsSettings, notifier: Notifier, push: Any = None, webhooks: Any = None
    ):
        self.settings, self.notifier, self.push = settings, notifier, push
        self.webhooks = webhooks
        self.checks = default_registry()
        self.checks.register("*", WindowRules())

    async def push_staff(
        self, session: AsyncSession, title: str, body: str, data: dict[str, str]
    ) -> None:
        """Push to every open account whose email is one of the editors' addresses."""
        emails = [e.lower() for e in self.settings.editors]
        if self.push is None or not emails:
            return
        subs = (
            await session.execute(
                select(User.sub).where(
                    func.lower(User.email).in_(emails),
                    User.deleted_at.is_(None),
                    User.disabled_at.is_(None),
                )
            )
        ).scalars()
        for sub in subs:
            try:
                await self.push(session, sub, title, body, data)
            except Exception:
                log.exception("could not push a CMS notice")

    async def notify_review_due(
        self, session: AsyncSession, item: Item, deadline: datetime
    ) -> None:
        for to in self.settings.editors:
            await self.notifier.queue(
                session,
                to,
                "review_due",
                {"title": item.slug, "deadline": deadline.strftime("%d %B %Y")},
            )
        await self.push_staff(
            session,
            f"Review due: {item.slug}",
            f"Check that it is still accurate by {deadline.strftime('%d %B %Y')}.",
            {"kind": "cms.review_due", "item_id": str(item.id)},
        )

    async def notify_staff(self, session: AsyncSession, c: Complaint, kind: str) -> None:
        due = c.ack_due_at if c.acknowledged_at is None and c.ack_due_at else c.resolve_due_at
        for to in self.settings.editors:
            await self.notifier.queue(
                session, to, "complaint_staff",
                {"reference": c.reference, "category": c.category, "level": c.level,
                 "headline": HEADLINES.get(kind, kind), "assigned_to": c.assigned_to or "nobody",
                 "due": due.strftime("%d %B %Y %H:%M UTC") if due else ""},
            )  # fmt: skip
        when = f", due {due.strftime('%d %B %Y %H:%M UTC')}" if due else ""
        await self.push_staff(
            session,
            f"Complaint {c.reference}: {HEADLINES.get(kind, kind)}",
            f"{c.category}, level {c.level}{when}",
            {"kind": "cms.complaint", "reference": c.reference},
        )

    async def on_change(
        self, session: AsyncSession, item: Item, event: str, info: dict[str, Any]
    ) -> None:
        """``story.published`` or ``story.unpublished`` to the organization's webhooks. The
        unpublish reason is internal and is not sent."""
        if self.webhooks is None:
            return
        data: dict[str, Any] = {"item_id": str(item.id), "slug": item.slug, "type": item.type}
        if event == "published":
            data |= {
                "lang": item.primary_lang,
                "version": info.get("version"),
                "published_at": item.published_at.isoformat() if item.published_at else None,
                "correction": info.get("correction"),
            }
        await self.webhooks.emit(session, item.org_id, f"story.{event}", data)

    def service(self, session: AsyncSession) -> CmsService:
        return CmsService(
            session,
            checks=self.checks,
            lifecycle=self.settings.lifecycle,
            notify_review_due=self.notify_review_due,
            on_change=self.on_change,
            translation_memory=self.settings.translation_memory,
            templates=self.settings.templates,
        )

    def desk(self, session: AsyncSession) -> ComplaintsDesk:
        return ComplaintsDesk(
            session,
            config=self.settings.complaints,
            mailer=self.notifier,
            notify_staff=self.notify_staff,
            cms=self.service(session),
        )


def principal_dependency(accounts: Accounts, account: Any, session: Any) -> Any:
    """Staff roles come from organization membership: owners and admins edit and review, members
    edit. With several organizations, send ``X-Org-Id``."""

    async def principal(
        u: Any = Depends(account),
        s: AsyncSession = Depends(session),
        x_org_id: str | None = Header(default=None),
    ) -> Principal:
        orgs = await accounts.list_orgs(s, u.sub)
        if x_org_id:
            orgs = [(o, r) for o, r in orgs if o.id == x_org_id]
        if len(orgs) != 1:
            raise HTTPException(
                400 if orgs else 403,
                "send X-Org-Id: you belong to several organizations"
                if orgs
                else "you are not a member of that organization",
            )
        org, role = orgs[0]
        roles = {"editor", "reviewer"} if role in ("owner", "admin") else {"editor"}
        return Principal(org.id, u.sub, frozenset(roles))

    return principal


def story_access(
    pw: Paywall,
    optional_user: Any,
    session: Any,
    *,
    secure_cookie: bool = True,
    receipts: bool = False,
) -> Any:
    """The paywall in front of the public story route: a FastAPI dependency giving the CMS a
    :data:`~tsp.cms.StoryCheck`. Each full or walled view counts as a read against the reader's meter,
    exactly as ``POST /paywall/read`` would, so the reader site needs no second call. Subscribers get
    the whole story when the paywall was built with a subscriber check (``Paywall(entitled=...)``).

    With ``receipts`` (the engage tables must exist), sending the whole story to a signed-in reader
    also starts their read receipt (``tsp.engage.Receipts.start``) for the story's id and published
    version, so the page's reading pings count; a walled preview never starts one."""

    async def dependency(
        request: Request,
        response: Response,
        uid: str | None = Depends(optional_user),
        s: AsyncSession = Depends(session),
    ) -> StoryCheck:
        async def check(story: ServedStory) -> StoryAccess:
            visitor = visitor_from_request(request, uid)
            item = PaywallItem(str(story.item_id), story.org_id, story.type, story.topic)
            d = await pw.check(s, visitor, item)
            await pw.record_read(s, visitor, item, d)
            started = False
            if receipts and d.allowed and uid:
                await Receipts(s).start(
                    uid,
                    story.org_id,
                    story.item_id,
                    story.version_id,
                    expected_seconds=story.reading_seconds,
                )
                started = True
            if d.set_cookie:
                response.set_cookie(
                    COOKIE,
                    d.set_cookie,
                    max_age=MAX_AGE_S,
                    httponly=True,
                    samesite="lax",
                    secure=secure_cookie,
                )
            return StoryAccess(
                full=d.allowed,
                reason=d.reason,
                remaining=d.remaining,
                wall=d.wall,
                require_account=d.require_account,
                receipt=started,
            )

        return check

    return dependency


def cms_translator(
    llm: Any, model: str | None = None, glossary: Mapping[str, str] | None = None
) -> Translator:
    """A ``translate`` callable for the CMS router, using ``tsp.ai.translate``. The model comes
    from ``CMS_TRANSLATE_MODEL`` (default ``auto``); glossary terms are enforced and checked."""
    chosen = model or os.environ.get("CMS_TRANSLATE_MODEL", "auto")
    terms = dict(glossary or {})

    async def run(text: str, target: str, source: str) -> tuple[str, list[str]]:
        t = await ai_translate(llm, text, target, terms, chosen, source_lang=source)
        return t.text, list(t.missing)

    return run


def auto_translate_settings(env: Mapping[str, str] | None = None) -> tuple[list[str], int]:
    """The languages the ``cms.translate_missing`` job drafts, from ``CMS_AUTO_TRANSLATE`` (comma
    separated, empty means off), and how many it drafts per run, from
    ``CMS_AUTO_TRANSLATE_LIMIT`` (default 10)."""
    env = os.environ if env is None else env
    langs = [x.strip() for x in env.get("CMS_AUTO_TRANSLATE", "").split(",") if x.strip()]
    return list(dict.fromkeys(langs)), int(env.get("CMS_AUTO_TRANSLATE_LIMIT", "10"))
