"""The subscriber check the paywall and engage submissions share: it follows the payments module's
own idea of a subscription that grants access, and can be narrowed to some plans."""

import asyncio
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from api_support import ALL_TABLES, app_db
from sqlalchemy import text
from tsp.accounts import Accounts
from tsp.db import Database, upgrade
from tsp.payments import Payments, RazorpayProvider
from tsp_api.subscribers import subscriber_check, subscriber_plans

DB = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
APP_DB = app_db(DB)
MIGRATIONS = Path(__file__).parents[1] / "migrations"
MODULES = ["tsp.audit", "tsp.compliance", "tsp.accounts", "tsp.payments"]
NOW = datetime.now(UTC)


async def _drop():
    d = Database(DB)
    async with d.session() as s:
        await s.execute(text("ALTER TABLE IF EXISTS audit_log DISABLE TRIGGER USER"))
        await s.execute(text(f"DROP TABLE IF EXISTS {ALL_TABLES} CASCADE"))
        await s.execute(text("DROP FUNCTION IF EXISTS tsp_audit_log_immutable() CASCADE"))
    await d.dispose()


async def _seed():
    """Readers, each owning one organization with one subscription (or none)."""
    rows = {
        # reader: (plan, status, period end)
        "active": ("reader_monthly", "active", NOW + timedelta(days=20)),
        "authenticated": ("reader_monthly", "authenticated", None),
        "grace": ("reader_monthly", "pending", NOW - timedelta(days=1)),
        "lapsed": ("reader_monthly", "pending", NOW - timedelta(days=30)),
        "cancelled_paid": ("reader_monthly", "cancelled", NOW + timedelta(days=5)),
        "cancelled_over": ("reader_monthly", "cancelled", NOW - timedelta(days=5)),
        "team": ("pro_monthly", "active", NOW + timedelta(days=20)),
        "free": None,
    }
    d = Database(DB)
    async with d.session() as s:
        for code in ("reader_monthly", "pro_monthly"):
            await s.execute(
                text(
                    "insert into plans (code, name, kind, amount, interval)"
                    " values (:c, :c, 'subscription', 100, 'month')"
                ),
                {"c": code},
            )
        for who, sub in rows.items():
            await s.execute(text("insert into users (sub) values (:u)"), {"u": who})
            await s.execute(
                text("insert into orgs (id, name, slug) values (:o, :o, :o)"), {"o": f"o-{who}"}
            )
            await s.execute(
                text("insert into memberships (org_id, user_sub, role) values (:o, :u, 'owner')"),
                {"o": f"o-{who}", "u": who},
            )
            if sub:
                await s.execute(
                    text(
                        "insert into subscriptions (id, org_id, plan_code, provider,"
                        " provider_subscription_id, status, current_period_end)"
                        " values (:i, :o, :p, 'razorpay', :i, :st, :end)"
                    ),
                    {"i": f"sub-{who}", "o": f"o-{who}", "p": sub[0], "st": sub[1], "end": sub[2]},
                )
    await d.dispose()


@pytest.fixture
def db():
    try:
        asyncio.run(_drop())
    except Exception:
        pytest.skip("local services not running (docker compose up -d)")
    asyncio.run(asyncio.to_thread(upgrade, DB, MIGRATIONS, modules=MODULES, app_url=APP_DB))
    asyncio.run(_seed())
    yield
    asyncio.run(_drop())


async def _who_counts(plans=None) -> set[str]:
    pay = Payments({"razorpay": RazorpayProvider("k", "s", "w")}, default_provider="razorpay")
    check = subscriber_check(Accounts(), pay, plans)
    assert check is not None
    d = Database(APP_DB)
    counted = set()
    async with d.session() as s:
        for who in (
            "active", "authenticated", "grace", "lapsed", "cancelled_paid", "cancelled_over",
            "team", "free", "nobody",
        ):  # fmt: skip
            if await check(s, who, "publisher"):
                counted.add(who)
    await d.dispose()
    return counted


def test_any_subscription_that_grants_access_counts(db):
    assert asyncio.run(_who_counts()) == {
        "active", "authenticated", "grace", "cancelled_paid", "team",
    }  # fmt: skip


def test_only_the_listed_plans_count_when_narrowed(db):
    assert asyncio.run(_who_counts({"reader_monthly"})) == {
        "active", "authenticated", "grace", "cancelled_paid",
    }  # fmt: skip


def test_nobody_is_a_subscriber_without_payments():
    assert subscriber_check(Accounts(), None) is None


def test_the_plan_list_comes_from_the_environment():
    assert subscriber_plans({}) is None
    assert subscriber_plans({"SUBSCRIBER_PLANS": " "}) is None
    assert subscriber_plans({"SUBSCRIBER_PLANS": "reader_monthly, reader_yearly"}) == {
        "reader_monthly",
        "reader_yearly",
    }
