from datetime import UTC, datetime, timedelta

import pytest
from payments_support import PLANS, captured, signed, staff
from sqlalchemy import select
from tsp.audit import AuditLog
from tsp.payments import CouponRedemption, NotAllowed, Payment
from tsp.payments.coupons import CouponError, create

ORG, USER = "org1", "user1"


async def open_checkout(pay, db, coupon, org=ORG, plan="credits_100"):
    async with db.session() as s:
        await pay.sync_plans(s, PLANS)
    async with db.session() as s:
        return await pay.start_checkout(
            s, org, plan, user_sub=USER, email="b@example.com", coupon=coupon
        )


async def make(db, code="LAUNCH", kind="percent", value=25, **kw):
    async with staff(db) as s:
        await create(s, code, kind, value, **kw)


async def test_percent_coupon_lowers_the_order_and_is_used_on_capture(db, pay, gateway):
    await make(db, "launch25", "percent", 25)
    co = await open_checkout(pay, db, " launch25 ")
    order = next(c for c in gateway.calls if c[1] == "/v1/orders")
    assert order[2]["amount"] == 8850  # 11800 less a quarter
    async with staff(db) as s:
        r = (await s.execute(select(CouponRedemption))).scalar_one()
        assert (r.code, r.discount, r.status) == ("LAUNCH25", 2950, "pending")
    body, headers = signed(captured("pay_1", co.payload["order_id"], amount=8850), "evt_1")
    async with db.session() as s:
        await pay.handle_webhook(s, "razorpay", body, headers)
    async with staff(db) as s:
        assert (await s.execute(select(CouponRedemption.status))).scalar_one() == "redeemed"
        assert (await s.execute(select(Payment.status))).scalar_one() == "captured"
        actions = (await s.execute(select(AuditLog.action))).scalars().all()
    assert "billing.coupon_redeemed" in actions


async def test_paying_the_full_price_with_a_coupon_order_is_a_mismatch(db, pay):
    await make(db)
    co = await open_checkout(pay, db, "LAUNCH")
    body, headers = signed(captured("pay_1", co.payload["order_id"], amount=11800), "evt_1")
    async with db.session() as s:
        await pay.handle_webhook(s, "razorpay", body, headers)
    async with staff(db) as s:
        assert (await s.execute(select(Payment.status))).scalar_one() == "amount_mismatch"
        assert (await s.execute(select(CouponRedemption.status))).scalar_one() == "pending"


@pytest.mark.parametrize(
    ("kw", "coupon", "plan", "why"),
    [
        ({}, "NOPE", "credits_100", "unknown"),
        ({"expires_at": datetime.now(UTC) - timedelta(days=1)}, "LAUNCH", "credits_100", "expired"),
        ({"plan_codes": ["other"]}, "LAUNCH", "credits_100", "not for that plan"),
        ({}, "LAUNCH", "pro_monthly", "subscriptions"),
        ({"kind": "fixed", "value": 500, "currency": "USD"}, "LAUNCH", "credits_100", "currency"),
        ({"kind": "fixed", "value": 11750, "currency": "INR"}, "LAUNCH", "credits_100", "minimum"),
    ],
)
async def test_coupon_refusals(db, pay, kw, coupon, plan, why):
    await make(db, **kw)
    with pytest.raises(NotAllowed, match=why):
        await open_checkout(pay, db, coupon, plan=plan)


async def test_max_uses_counts_reservations_and_captures(db, pay):
    await make(db, max_uses=1)
    await open_checkout(pay, db, "LAUNCH")
    with pytest.raises(NotAllowed, match="used up"):
        await open_checkout(pay, db, "LAUNCH", org="org2")
    # an unpaid reservation lapses after an hour
    async with staff(db) as s:
        r = (await s.execute(select(CouponRedemption))).scalar_one()
        r.created_at = datetime.now(UTC) - timedelta(hours=2)
    await open_checkout(pay, db, "LAUNCH", org="org2")


async def test_redemptions_are_private_to_their_organization(db, pay):
    await make(db)
    await open_checkout(pay, db, "LAUNCH")
    async with db.session() as s:
        from tsp.db import scope_org

        await scope_org(s, "org2")
        assert (await s.execute(select(CouponRedemption))).all() == []


async def test_bad_coupon_definitions_are_refused(db):
    for kw in (
        {"kind": "percent", "value": 101},
        {"kind": "fixed", "value": 500},
        {"kind": "bogus", "value": 5},
    ):
        with pytest.raises(CouponError):
            await make(db, "X1", **kw)
    await make(db, "X1")
    with pytest.raises(CouponError, match="exists"):
        await make(db, "x1")
