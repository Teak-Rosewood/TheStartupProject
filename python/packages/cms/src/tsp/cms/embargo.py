"""Embargoes: a story that may be published and approved but is not shown to readers until a time.

The time lives in the item's ``attrs["embargo_until"]`` as an ISO 8601 UTC string (no schema
change). Public lists, story pages, related stories, feeds and the corrections log leave an
embargoed story out; the editor API still shows it. An embargo ends by itself when its time passes.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import ColumnElement, DateTime, cast, or_

from .models import Item

KEY = "embargo_until"


def embargo_of(item: Item) -> datetime | None:
    raw = (item.attrs or {}).get(KEY)
    if not raw:
        return None
    try:
        at = datetime.fromisoformat(str(raw))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def is_embargoed(item: Item, now: datetime) -> bool:
    """True while the story's embargo time is still ahead."""
    at = embargo_of(item)
    return at is not None and at > now


def not_embargoed(now: datetime) -> ColumnElement[bool]:
    """SQL condition for ``Item`` rows readers may see at ``now``. A value that is not a time
    never hides a story (``set_embargo`` only writes valid ones)."""
    raw: Any = Item.attrs[KEY].astext
    return or_(raw.is_(None), raw == "", cast(raw, DateTime(timezone=True)) <= now)
