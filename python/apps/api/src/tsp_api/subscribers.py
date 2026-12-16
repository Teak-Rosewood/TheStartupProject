"""Who counts as a paying reader: the one subscriber check the paywall and engage submissions share."""

from __future__ import annotations

import os
from collections.abc import Collection, Mapping
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from tsp.accounts import Accounts
from tsp.paywall import Entitled


def subscriber_plans(env: Mapping[str, str] | None = None) -> frozenset[str] | None:
    """``SUBSCRIBER_PLANS``: comma separated plan codes that make a reader a subscriber. Unset, any
    paid plan does. Set it when your catalogue sells more than reader plans (a newsroom's own
    software plan, say) and only some of them should open the paywall."""
    e = os.environ if env is None else env
    codes = frozenset(c.strip() for c in e.get("SUBSCRIBER_PLANS", "").split(",") if c.strip())
    return codes or None


def subscriber_check(
    accounts: Accounts, payments: Any | None, plans: Collection[str] | None = None
) -> Entitled | None:
    """A reader is a subscriber when an organization they belong to has a subscription that grants
    access right now, by the payments module's own rules: active or authenticated, inside the grace
    period after a failed renewal, or cancelled with paid-for time left. With ``plans``, only
    subscriptions to those plan codes count. ``None`` when payments are off, so nobody is.

    The publisher's organization (the third argument) is not consulted: a reader subscribes once,
    through their own organization, and the kit has one catalogue."""
    if payments is None:
        return None
    allowed = frozenset(plans) if plans else None

    async def entitled(session: AsyncSession, user_id: str, org_id: str) -> bool:
        for org, _role in await accounts.list_orgs(session, user_id):
            ent = await payments.entitlements(session, org.id)
            if ent.subscription_status is None:  # no subscription that grants access
                continue
            if allowed is None or ent.plan_code in allowed:
                return True
        return False

    return entitled
