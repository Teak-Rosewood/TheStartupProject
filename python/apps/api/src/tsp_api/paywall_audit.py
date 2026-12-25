"""Audit rows for paywall gift links: who made one, and each time a new reader used one up."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession
from tsp.audit import Actor, record
from tsp.paywall import Item


async def audit_gift(session: AsyncSession, event: str, who: str, item: Item, link: str) -> None:
    """``Paywall(on_gift=audit_gift)``. ``link`` is a fingerprint of the token, never the token;
    ``who`` is the giver, or for a redemption the reader's account or anonymous meter."""
    await record(
        session,
        f"paywall.gift_{event}",
        actor=Actor(who),
        target=("paywall_gift", link),
        org_id=item.org_id,
        item_id=item.id,
    )
