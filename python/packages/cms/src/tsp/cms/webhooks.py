"""Payloads for the story webhooks: ``story.published``, ``story.updated``, ``story.unpublished``.

Use :func:`story_hook` as ``CmsService(on_change=...)``: it turns each change into an event name
and a JSON payload, and hands them to your ``emit(session, org_id, event, data)``
(``tsp.notify.Webhooks.emit`` fits). Signing, retries and delivery are the webhook service's.

- ``story.published``: an item goes live, now or on schedule.
- ``story.updated``: a story that was already live is replaced by a corrected version
  (``correction`` says which kind). It keeps its first publication date.
- ``story.unpublished``: an item is taken down. The reason stays internal and is not sent.

The payload carries what a receiver needs to refresh a cache, a feed or a search index without
calling back: ids, slug, type, the primary language, title, summary, public URL, every published
language with its URL, topics and times. A receiver that wants the body fetches the story from the
public API.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.db import rescope_org

from .models import Item, Variant, Version
from .service import OnChange

STORY_EVENTS: tuple[str, ...] = ("story.published", "story.updated", "story.unpublished")
Emit = Callable[[AsyncSession, str, str, dict[str, Any]], Awaitable[Any]]


def story_event(event: str, info: dict[str, Any]) -> str:
    """The webhook event for a CMS change: ``published`` with a ``correction`` replaced a live story."""
    if event == "published":
        return "story.updated" if info.get("correction") else "story.published"
    if event == "unpublished":
        return "story.unpublished"
    raise ValueError(f"no story event for {event!r}")


def _iso(d: datetime | None) -> str | None:
    return d.isoformat() if d else None


def _url(base_url: str, lang: str, slug: str) -> str:
    return f"{base_url.rstrip('/')}/{lang}/{slug}"


async def story_payload(
    session: AsyncSession, item: Item, event: str, info: dict[str, Any], *, base_url: str
) -> dict[str, Any]:
    """The JSON body for ``story_event(event, info)``."""
    name = story_event(event, info)
    base: dict[str, Any] = {
        "item_id": str(item.id),
        "slug": item.slug,
        "type": item.type,
        "lang": item.primary_lang,
        "url": _url(base_url, item.primary_lang, item.slug),
    }
    if name == "story.unpublished":
        return base
    await rescope_org(session, item.org_id)
    v = (
        await session.execute(select(Version).where(Version.id == item.published_version_id))
    ).scalar_one_or_none()
    langs = {item.primary_lang}
    langs |= set(
        (
            await session.execute(
                select(Variant.lang).where(Variant.item_id == item.id, Variant.state == "published")
            )
        ).scalars()
    )
    ordered = [item.primary_lang, *sorted(langs - {item.primary_lang})]
    return base | {
        "title": v.title if v else "",
        "summary": v.summary if v else "",
        "version": info.get("version"),
        "topics": list(item.topics),
        "langs": [{"lang": lg, "url": _url(base_url, lg, item.slug)} for lg in ordered],
        "published_at": _iso(item.published_at),
        "updated_at": _iso(v.created_at) if v and name == "story.updated" else None,
        "correction": info.get("correction"),
    }


def story_hook(emit: Emit, *, base_url: str) -> OnChange:
    """An ``on_change`` for ``CmsService`` that sends the story events through ``emit``."""

    async def on_change(
        session: AsyncSession, item: Item, event: str, info: dict[str, Any]
    ) -> None:
        data = await story_payload(session, item, event, info, base_url=base_url)
        await emit(session, item.org_id, story_event(event, info), data)

    return on_change
