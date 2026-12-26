"""Story feeds in three formats (RSS 2.0, Atom, JSON Feed 1.1) with the caching headers feed
readers and CDNs use: ``ETag`` and ``Last-Modified`` with 304 answers, and ``Cache-Control``."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from email.utils import format_datetime, parsedate_to_datetime
from typing import Any
from xml.sax.saxutils import escape

from fastapi import Request, Response

from .models import Item, Version

# Characters XML 1.0 cannot carry, even escaped: one in a title would make a reader reject the feed.
_NOT_XML = dict.fromkeys(
    [c for c in range(0x20) if chr(c) not in "\t\n\r"] + [*range(0xD800, 0xE000), 0xFFFE, 0xFFFF]
)

Story = tuple[Item, Version]

RSS_TYPE = "application/rss+xml"
ATOM_TYPE = "application/atom+xml"
JSON_TYPE = "application/feed+json"


def _clean(value: str) -> str:
    return escape(value.translate(_NOT_XML))


def _utc(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def _iso(d: datetime) -> str:
    return _utc(d).isoformat().replace("+00:00", "Z")


def newest(stories: Sequence[Story]) -> datetime | None:
    """When the feed last changed: the latest publication or version time among its stories."""
    times = [_utc(t) for i, v in stories for t in (i.published_at, v.created_at) if t is not None]
    return max(times) if times else None


def rss(title: str, base_url: str, stories: Sequence[Story], *, lang: str | None = None) -> str:
    base = base_url.rstrip("/")
    items = "".join(
        f"<item><title>{_clean(v.title)}</title><link>{_clean(f'{base}/{i.slug}')}</link>"
        f'<guid isPermaLink="false">{i.id}</guid>'
        + (f"<pubDate>{format_datetime(_utc(i.published_at))}</pubDate>" if i.published_at else "")
        + "".join(f"<category>{_clean(t)}</category>" for t in i.topics)
        + f"<description>{_clean(v.summary)}</description></item>"
        for i, v in stories
    )
    last = newest(stories)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<rss version="2.0"><channel><title>{_clean(title)}</title><link>{_clean(base_url)}</link>'
        f"<description>{_clean(title)}</description>"
        + (f"<language>{_clean(lang)}</language>" if lang else "")
        + (f"<lastBuildDate>{format_datetime(last)}</lastBuildDate>" if last else "")
        + f"{items}</channel></rss>"
    )


def atom(
    title: str,
    base_url: str,
    stories: Sequence[Story],
    *,
    self_url: str,
    lang: str | None = None,
) -> str:
    base = base_url.rstrip("/")
    last = newest(stories)
    entries = "".join(
        f"<entry><title>{_clean(v.title)}</title>"
        f'<link rel="alternate" href="{_clean(f"{base}/{i.slug}")}"/>'
        f"<id>urn:uuid:{i.id}</id>"
        f"<updated>{_iso(max(t for t in (i.published_at, v.created_at) if t is not None))}</updated>"
        + (f"<published>{_iso(i.published_at)}</published>" if i.published_at else "")
        + "".join(f'<category term="{_clean(t)}"/>' for t in i.topics)
        + f"<summary>{_clean(v.summary)}</summary></entry>"
        for i, v in stories
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<feed xmlns="http://www.w3.org/2005/Atom"{f" xml:lang={chr(34)}{_clean(lang)}{chr(34)}" if lang else ""}>'
        f"<title>{_clean(title)}</title>"
        f'<link rel="self" href="{_clean(self_url)}"/><link rel="alternate" href="{_clean(base_url)}"/>'
        f"<id>{_clean(self_url)}</id>"
        f"<updated>{_iso(last or datetime(1970, 1, 1, tzinfo=UTC))}</updated>{entries}</feed>"
    )


def json_feed(
    title: str,
    base_url: str,
    stories: Sequence[Story],
    *,
    self_url: str,
    lang: str | None = None,
) -> str:
    base = base_url.rstrip("/")
    feed: dict[str, Any] = {
        "version": "https://jsonfeed.org/version/1.1",
        "title": title,
        "home_page_url": base_url,
        "feed_url": self_url,
        "items": [
            {
                "id": str(i.id),
                "url": f"{base}/{i.slug}",
                "title": v.title,
                "summary": v.summary,
                **({"date_published": _iso(i.published_at)} if i.published_at else {}),
                "date_modified": _iso(max(t for t in (i.published_at, v.created_at) if t)),
                "tags": list(i.topics),
                "language": v.lang,
            }
            for i, v in stories
        ],
    }
    if lang:
        feed["language"] = lang
    return json.dumps(feed, ensure_ascii=False)


def conditional(
    request: Request,
    body: str,
    media_type: str,
    last_modified: datetime | None,
    *,
    max_age: int = 300,
) -> Response:
    """The feed with ``ETag``, ``Last-Modified`` and ``Cache-Control``; ``304`` without a body when
    the request's ``If-None-Match`` (or, without that, ``If-Modified-Since``) shows the reader
    already has it."""
    etag = '"' + hashlib.sha256(body.encode()).hexdigest()[:32] + '"'
    headers = {
        "ETag": etag,
        "Cache-Control": f"public, max-age={max_age}",
        "Vary": "Accept-Encoding",
    }
    if last_modified is not None:
        headers["Last-Modified"] = format_datetime(
            _utc(last_modified).replace(microsecond=0), usegmt=True
        )
    inm = request.headers.get("if-none-match")
    fresh = False
    if inm is not None:
        fresh = inm.strip() == "*" or etag in {t.strip().removeprefix("W/") for t in inm.split(",")}
    elif last_modified is not None and (ims := request.headers.get("if-modified-since")):
        try:
            fresh = _utc(last_modified).replace(microsecond=0) <= _utc(parsedate_to_datetime(ims))
        except (TypeError, ValueError):
            fresh = False
    if fresh:
        return Response(status_code=304, headers=headers)
    return Response(body, media_type=media_type, headers=headers)
