"""Coupon codes for one-time plans and credit packs.

A coupon lowers the order's amount before it is sent to the gateway, so what the buyer pays, what
is invoiced and what the amount check expects are all the discounted figure. Subscriptions are
not covered: their price lives in the gateway's plan, so use the gateway's own coupons there.

Using a code reserves it at checkout; the reservation counts against ``max_uses`` for an hour,
becomes a use when the payment is captured, and lapses if it never is.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.audit import Actor, record
from tsp.db import all_orgs_scope

from .models import Coupon, CouponRedemption, Plan

HOLD = timedelta(hours=1)
MIN_AMOUNT = 100  # the smallest order the gateways accept, in minor units


class CouponError(Exception):
    code = "coupon_invalid"


@dataclass(frozen=True)
class Quote:
    coupon: Coupon
    discount: int
    amount: int


def normalise(code: str) -> str:
    return code.strip().upper()


async def create(
    session: AsyncSession,
    code: str,
    kind: str,
    value: int,
    *,
    currency: str | None = None,
    plan_codes: list[str] | None = None,
    max_uses: int | None = None,
    expires_at: datetime | None = None,
    actor: Actor | None = None,
) -> Coupon:
    code = normalise(code)
    if not code.replace("-", "").replace("_", "").isalnum():
        raise CouponError("a code is letters, digits, - and _")
    if kind == "percent" and not 1 <= value <= 100:
        raise CouponError("a percentage is 1 to 100")
    if kind == "fixed" and (value <= 0 or not currency):
        raise CouponError("a fixed discount needs an amount and a currency")
    if kind not in ("percent", "fixed"):
        raise CouponError("kind is percent or fixed")
    if await session.get(Coupon, code):
        raise CouponError("that code exists")
    row = Coupon(
        code=code,
        kind=kind,
        value=value,
        currency=currency.upper() if currency else None,
        plan_codes=plan_codes or [],
        max_uses=max_uses,
        expires_at=expires_at,
    )
    session.add(row)
    await session.flush()
    await record(
        session,
        "billing.coupon_created",
        actor=actor or Actor(None, "system"),
        target=("coupon", code),
        kind=kind,
        value=value,
    )
    return row


async def _used(session: AsyncSession, code: str, now: datetime) -> int:
    async with all_orgs_scope(session):  # every organization's uses count, not just the caller's
        return (
            await session.execute(
                select(func.count())
                .select_from(CouponRedemption)
                .where(
                    CouponRedemption.code == code,
                    (CouponRedemption.status == "redeemed")
                    | (CouponRedemption.created_at > now - HOLD),
                )
            )
        ).scalar_one()


async def quote(
    session: AsyncSession,
    code: str,
    plan: Plan,
    *,
    lock: bool = False,
    now: datetime | None = None,
) -> Quote:
    """What ``code`` takes off ``plan``, or CouponError saying why not. With ``lock`` the coupon row
    is held to the end of the transaction so parallel checkouts cannot pass ``max_uses``."""
    now = now or datetime.now(UTC)
    stmt = select(Coupon).where(Coupon.code == normalise(code))
    row = (await session.execute(stmt.with_for_update() if lock else stmt)).scalar_one_or_none()
    if row is None or not row.active:
        raise CouponError("unknown code")
    if row.expires_at and row.expires_at <= now:
        raise CouponError("this code has expired")
    if plan.kind == "subscription":
        raise CouponError("codes do not apply to subscriptions")
    if row.plan_codes and plan.code not in row.plan_codes:
        raise CouponError("this code is not for that plan")
    if row.kind == "fixed" and (row.currency or "").upper() != plan.currency.upper():
        raise CouponError("this code is in another currency")
    if row.max_uses is not None and await _used(session, row.code, now) >= row.max_uses:
        raise CouponError("this code has been used up")
    discount = plan.amount * row.value // 100 if row.kind == "percent" else row.value
    if plan.amount - discount < MIN_AMOUNT:
        raise CouponError("the discount leaves less than the gateway's minimum")
    return Quote(row, discount, plan.amount - discount)


async def reserve(session: AsyncSession, q: Quote, org_id: str, payment_id: str) -> None:
    session.add(
        CouponRedemption(
            code=q.coupon.code, org_id=org_id, payment_id=payment_id, discount=q.discount
        )
    )
    await session.flush()


async def redeem(session: AsyncSession, payment_id: str, org_id: str) -> None:
    """The payment was captured: the reservation becomes a use (idempotent)."""
    row = (
        await session.execute(
            select(CouponRedemption).where(CouponRedemption.payment_id == payment_id)
        )
    ).scalar_one_or_none()
    if row is None or row.status == "redeemed":
        return
    row.status = "redeemed"
    await record(
        session,
        "billing.coupon_redeemed",
        actor=Actor(None, "system"),
        target=("payment", payment_id),
        org=org_id,
        code=row.code,
        discount=row.discount,
    )
