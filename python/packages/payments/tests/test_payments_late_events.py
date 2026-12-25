"""Events that arrive late, twice or in a newer shape must not move money that is already recorded."""

import hashlib
import hmac
import json
import time

import httpx
from payments_support import PLANS, captured, signed, staff
from sqlalchemy import select
from tsp.audit import AuditLog
from tsp.payments import Invoice, Payment, Refund, StripeProvider

ORG, USER = "org1", "user1"
STRIPE_SECRET = "whsec_test"


async def checkout(pay, db, plan="credits_100"):
    async with db.session() as s:
        await pay.sync_plans(s, PLANS)
    async with db.session() as s:
        return await pay.start_checkout(s, ORG, plan, user_sub=USER, email="buyer@example.com")


async def deliver(pay, db, event, event_id):
    body, headers = signed(event, event_id)
    async with db.session() as s:
        return await pay.handle_webhook(s, "razorpay", body, headers)


async def the_payment(pay, db):
    async with staff(db) as s:
        p = (await s.execute(select(Payment))).scalar_one()
        return p, await pay.credit_balance(s, ORG)


def failed(payment_id, order_id):
    event = captured(payment_id, order_id)
    event["event"] = "payment.failed"
    return event


async def test_a_late_failure_does_not_replace_the_payment_that_went_through(db, pay):
    order = (await checkout(pay, db)).payload["order_id"]
    await deliver(pay, db, captured("pay_ok", order), "evt_1")
    await deliver(pay, db, failed("pay_first_try", order), "evt_2")
    p, balance = await the_payment(pay, db)
    assert (p.status, p.provider_payment_id, balance) == ("captured", "pay_ok", 100)


async def test_an_order_paid_twice_is_flagged_and_granted_once(db, pay):
    order = (await checkout(pay, db)).payload["order_id"]
    await deliver(pay, db, captured("pay_a", order), "evt_1")
    await deliver(pay, db, captured("pay_b", order), "evt_2")
    p, balance = await the_payment(pay, db)
    assert (p.provider_payment_id, balance) == ("pay_a", 100)
    async with staff(db) as s:
        assert "billing.extra_payment" in (await s.execute(select(AuditLog.action))).scalars().all()


async def test_the_amount_is_still_checked_after_a_failed_attempt(db, pay):
    order = (await checkout(pay, db)).payload["order_id"]
    await deliver(pay, db, failed("pay_1", order), "evt_1")
    await deliver(pay, db, captured("pay_2", order, amount=100), "evt_2")
    await deliver(pay, db, captured("pay_2", order, amount=100), "evt_3")  # a second announcement
    p, balance = await the_payment(pay, db)
    assert (p.status, balance) == ("amount_mismatch", 0)


async def test_the_same_number_in_another_currency_grants_nothing(db, pay):
    order = (await checkout(pay, db)).payload["order_id"]
    await deliver(pay, db, captured("pay_1", order, currency="USD"), "evt_1")
    p, balance = await the_payment(pay, db)
    assert (p.status, balance) == ("amount_mismatch", 0)


async def test_stripe_on_a_newer_api_version_links_the_payment_and_adds_up_refunds(db, pay):
    pay.providers["stripe"] = StripeProvider(
        "sk_test",
        STRIPE_SECRET,
        success_url="https://app/ok",
        cancel_url="https://app/no",
        http=httpx.AsyncClient(
            transport=httpx.MockTransport(lambda r: httpx.Response(200, json={}))
        ),
    )
    async with db.session() as s:
        await pay.sync_plans(s, PLANS)

    async def stripe(event_id, name, obj):
        body = json.dumps({"id": event_id, "type": name, "data": {"object": obj}}).encode()
        t = int(time.time())
        sig = hmac.new(STRIPE_SECRET.encode(), f"{t}.".encode() + body, hashlib.sha256)
        headers = {"Stripe-Signature": f"t={t},v1={sig.hexdigest()}"}
        async with db.session() as s:
            await pay.handle_webhook(s, "stripe", body, headers)

    details = {"subscription": "sub_1", "metadata": {"org_id": ORG, "plan": "pro_monthly"}}
    await stripe(
        "evt_1",
        "invoice.paid",
        {
            "id": "in_1",
            "amount_paid": 11800,
            "currency": "inr",
            "parent": {"type": "subscription_details", "subscription_details": details},
        },
    )
    await stripe(
        "evt_2",
        "invoice_payment.paid",
        {"invoice": "in_1", "payment": {"type": "payment_intent", "payment_intent": "pi_1"}},
    )

    def refunded(total):
        return {"id": "ch_1", "payment_intent": "pi_1", "amount_refunded": total, "currency": "inr"}

    await stripe("evt_3", "charge.refunded", refunded(3000))
    await stripe("evt_4", "charge.refunded", refunded(5000))
    await stripe("evt_5", "charge.refunded", refunded(3000))  # the older total, arriving late

    async with staff(db) as s:
        p = (await s.execute(select(Payment))).scalar_one()
        assert (p.status, p.refunded_amount) == ("partially_refunded", 5000)
        assert sorted((await s.execute(select(Refund.amount))).scalars()) == [2000, 3000]
        notes = await s.execute(select(Invoice.total).where(Invoice.kind == "credit_note"))
        assert sorted(notes.scalars()) == [2000, 3000]
