"""A person's waitlist signup, linked analytics events and referrals: in their data export and
removed with their account. In-app feedback registers itself (:mod:`tsp.growth.feedback`)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from . import referrals
from .models import Event, Lead, Referral, ReferralCode


def register_with_compliance(
    compliance: Any, email_of: Callable[[AsyncSession, str], Awaitable[str | None]]
) -> None:
    """``email_of(session, sub)`` returns the user's email (or None): the waitlist is keyed by it."""

    async def signup(session: AsyncSession, sub: str) -> Lead | None:
        email = await email_of(session, sub)
        if not email:
            return None
        return (
            await session.execute(select(Lead).where(Lead.email == email.lower()))
        ).scalar_one_or_none()

    async def export(session: AsyncSession, sub: str) -> dict[str, Any]:
        lead = await signup(session, sub)
        events = (
            await session.execute(
                select(Event).where(Event.user_sub == sub).order_by(Event.ts, Event.id)
            )
        ).scalars()
        code = (
            await session.execute(select(ReferralCode.code).where(ReferralCode.owner_sub == sub))
        ).scalar_one_or_none()
        came_with = (
            await session.execute(select(Referral.code).where(Referral.referred_sub == sub))
        ).scalar_one_or_none()
        return {
            "waitlist": None
            if lead is None
            else {
                "email": lead.email,
                "source": lead.source,
                "attribution": lead.attribution,
                "consent_text": lead.consent_text,
                "joined_at": lead.created_at,
                "confirmed_at": lead.confirmed_at,
                "unsubscribed_at": lead.unsubscribed_at,
            },
            "events": [
                {"name": e.name, "at": e.ts, "path": e.path, "properties": e.properties}
                for e in events
            ],
            "referrals": {
                "your_code": code,
                "people_you_referred": await referrals.count(session, sub),
                "code_you_joined_with": came_with,
            },
        }

    async def erase(session: AsyncSession, sub: str) -> None:
        lead = await signup(session, sub)
        if lead is not None:
            await session.delete(lead)
        await session.execute(delete(Event).where(Event.user_sub == sub))
        await session.execute(delete(Referral).where(Referral.referred_sub == sub))
        # Their code stops working. Rows of people it brought name only those people.
        await session.execute(delete(ReferralCode).where(ReferralCode.owner_sub == sub))

    compliance.register_exporter("growth", export)
    compliance.register_eraser("growth", erase)
