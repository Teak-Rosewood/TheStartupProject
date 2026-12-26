"""Read what the organization published in the CMS, in the shape ``tsp.distribute`` takes."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.cms import not_embargoed
from tsp.cms.models import Item as CmsItem
from tsp.cms.models import Variant as CmsVariant
from tsp.cms.models import Version
from tsp.db import rescope_org
from tsp.distribute import Item, Variant


async def published_items(
    session: AsyncSession,
    org_id: str,
    *,
    since: datetime | None = None,
    paywalled_types: Sequence[str] = (),
    limit: int = 5000,
) -> list[Item]:
    """The organization's published CMS items, newest first, each with every published language.

    The primary language comes from the published version; another language counts only once its
    variant is published (what ``CmsService.get_published`` would serve). An item whose ``type`` is in
    ``paywalled_types`` is marked as gated, so its structured data says so."""
    await rescope_org(session, org_id)  # the CMS tables have row-level security
    now = datetime.now(UTC)  # a story under embargo is not for sitemaps, cards or the newsletter
    q = (
        select(CmsItem, Version)
        .join(Version, Version.id == CmsItem.published_version_id)
        .where(CmsItem.org_id == org_id, CmsItem.state == "published", not_embargoed(now))
    )
    if since is not None:
        q = q.where(CmsItem.published_at >= since)
    rows = (await session.execute(q.order_by(CmsItem.published_at.desc()).limit(limit))).all()
    if not rows:
        return []
    others: dict[uuid.UUID, dict[str, Variant]] = {}
    # by join, not by a list of ids: a long archive has more ids than one query takes parameters
    variants_of = (
        select(CmsVariant.item_id, CmsVariant.lang, Version.title, Version.summary)
        .join(Version, Version.id == CmsVariant.version_id)
        .join(CmsItem, CmsItem.id == CmsVariant.item_id)
        .where(
            CmsItem.org_id == org_id,
            CmsItem.state == "published",
            CmsVariant.state == "published",
            not_embargoed(now),
        )
    )
    if since is not None:
        variants_of = variants_of.where(CmsItem.published_at >= since)
    found = await session.execute(variants_of)
    for item_id, lang, title, summary in found.all():
        others.setdefault(item_id, {})[lang] = Variant(title=title, summary=summary or "")
    out = []
    for item, version in rows:
        variants = {
            lang: v for lang, v in others.get(item.id, {}).items() if lang != item.primary_lang
        }
        variants[item.primary_lang] = Variant(title=version.title, summary=version.summary or "")
        assert item.published_at is not None  # set by every publish
        out.append(
            Item(
                id=str(item.id),
                slug=item.slug,
                published_at=item.published_at,
                # a correction keeps published_at; the sitemap and structured data say it changed
                updated_at=version.created_at if version.created_at > item.published_at else None,
                variants=variants,
                free=item.type not in paywalled_types,
                section=item.type,
                keywords=tuple(str(k) for k in item.attrs.get("keywords", ())),
                topics=tuple(item.topics or ()),
            )
        )
    return out
