"""Rows for tests: a user, an organization with an owner, a CMS story."""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from tsp.accounts import Accounts, Org, User
from tsp.cms import CmsService

_BODY = [{"type": "paragraph", "text": "Body."}]


async def make_user(
    session: AsyncSession, sub: str, *, email: str | None = None, accounts: Accounts | None = None
) -> User:
    """A user with a verified email (``<sub>@example.com`` unless given)."""
    return await (accounts or Accounts()).ensure_user(
        session, sub, email=email or f"{sub}@example.com", email_verified=True
    )


async def make_org(
    session: AsyncSession,
    owner_sub: str,
    name: str = "Test org",
    *,
    accounts: Accounts | None = None,
) -> Org:
    """An organization with ``owner_sub`` as its owner; the owner's profile is created if missing."""
    acc = accounts or Accounts()
    await acc.ensure_user(session, owner_sub)
    return await acc.create_org(session, owner_sub, name)


async def make_story(
    session: AsyncSession,
    org_id: str,
    slug: str,
    *,
    title: str = "Title",
    body: list[dict[str, Any]] | None = None,
    kind: str = "story",
    lang: str = "en",
    author: str = "test",
) -> Any:
    """A draft CMS item with one saved version; returns the item."""
    cms = CmsService(session)
    item = await cms.create(org_id, kind, slug, author)
    await cms.save_version(
        org_id, item.id, lang, title=title, body=body or _BODY, created_by=author
    )
    return item
