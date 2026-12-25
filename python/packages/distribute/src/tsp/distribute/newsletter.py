"""Newsletter digests, sent through ``tsp.notify`` as marketing email. Consent, suppression and the
unsubscribe link are enforced by the notifier. Open and click tracking are not built: links point
straight at your site and there is no tracking pixel."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy.ext.asyncio import AsyncSession
from tsp.i18n import Catalog
from tsp.notify.mailer import MARKETING, Notifier, normalize_topic

from .items import Item

TEMPLATE = "digest"
Segment = Literal["all", "subscribers", "free"]


def templates_dir() -> Path:
    """Pass this to ``Templates(...)`` so the notifier can find the ``digest`` template."""
    return Path(__file__).parent / "templates"


@dataclass(frozen=True)
class Recipient:
    email: str
    lang: str = "en"
    subscriber: bool = False  # paying reader
    topics: frozenset[str] = frozenset()  # only items on these topics; empty means everything
    send_hour: int | None = None  # local hour (0-23) the reader wants it at; None means now
    tz: str | None = None  # IANA zone of send_hour


def in_segment(r: Recipient, segment: Segment) -> bool:
    return segment == "all" or (segment == "subscribers") == r.subscriber


def items_for(r: Recipient, items: Iterable[Item]) -> list[Item]:
    """The items a reader's topic choice lets through: everything when they chose none, otherwise
    the items with at least one of their topics."""
    items = list(items)
    if not r.topics:
        return items
    want = {normalize_topic(t) for t in r.topics}
    return [i for i in items if want & {normalize_topic(t) for t in i.topics}]


def send_time(r: Recipient, now: datetime) -> datetime | None:
    """When to send to ``r``: the next time their local clock reads ``send_hour`` o'clock, at most 24
    hours ahead, or ``None`` (send now) when they set no hour. An unknown zone counts as UTC."""
    if r.send_hour is None:
        return None
    try:
        zone = ZoneInfo(r.tz or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo("UTC")
    now = now if now.tzinfo else now.replace(tzinfo=UTC)
    local = now.astimezone(zone)
    target = local.replace(hour=r.send_hour, minute=0, second=0, microsecond=0)
    if target < local:  # today's hour has passed: tomorrow's
        target = (target.replace(tzinfo=None) + timedelta(days=1)).replace(tzinfo=zone)
    return target.astimezone(UTC)


def digest_context(
    items: Iterable[Item], lang: str, base_url: str, catalog: Catalog, *, default_lang: str = "en"
) -> dict[str, Any]:
    """Everything the template needs, already translated. Items that have no variant in ``lang``
    appear in the default language rather than being dropped."""
    rows = []
    for item in items:
        code, v = item.variant(lang, default_lang)
        rows.append({"title": v.title, "summary": v.summary, "url": item.url(base_url, code)})
    return {
        "lang": lang,
        "subject_line": catalog.t("newsletter.subject", lang, count=len(rows)),
        "intro": catalog.t("newsletter.intro", lang),
        "read_more": catalog.t("newsletter.read_more", lang),
        "items": rows,
    }


async def send_digest(
    session: AsyncSession,
    notifier: Notifier,
    catalog: Catalog,
    items: list[Item],
    recipients: Iterable[Recipient],
    *,
    segment: Segment = "all",
    languages: Iterable[str] = ("en",),
    default_lang: str = "en",
    now: datetime | None = None,
    skipped: list[str] | None = None,
) -> dict[str, int]:
    """Queue one digest per recipient in their language. Returns how many were queued per language.
    A recipient whose language is not in ``languages`` gets the default language. Whether each message
    is actually sent is decided at delivery: no marketing consent or a suppressed address means no email.

    A recipient with ``topics`` gets only the items on those topics, and none at all (their address
    is added to ``skipped``) when nothing matches. A recipient with ``send_hour`` has the message
    held until that local hour (``now`` is the clock, for tests)."""
    allowed = set(languages)
    now = now or datetime.now(UTC)
    counts: dict[str, int] = {}
    contexts: dict[tuple[str, tuple[str, ...]], dict[str, Any]] = {}
    for r in recipients:
        if not in_segment(r, segment):
            continue
        mine = items_for(r, items)
        if not mine:
            if skipped is not None:
                skipped.append(r.email)
            continue
        lang = r.lang if r.lang in allowed else default_lang
        key = (lang, tuple(i.id for i in mine))  # readers with the same items share one rendering
        ctx = contexts.get(key)
        if ctx is None:
            ctx = contexts[key] = digest_context(
                mine, lang, notifier.base_url, catalog, default_lang=default_lang
            )
        await notifier.queue(
            session, r.email, TEMPLATE, ctx, category=MARKETING, send_at=send_time(r, now)
        )
        counts[lang] = counts.get(lang, 0) + 1
    return counts
