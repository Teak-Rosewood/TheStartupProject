import asyncio
import os
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError
from tsp.db import Database, scope_all_orgs, scope_org, upgrade
from tsp.metering import (
    Rates,
    RateTable,
    UsageRecord,
    estimate_tokens,
    price_credits,
    rates_for,
    record_usage,
    summary,
    usage_count,
)

URL = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
APP_ROLE = "tsp_metering_app"  # an ordinary role, so row-level security binds


def test_pricing_rounds_up_and_has_a_minimum():
    r = Rates(in_per_1k=1, out_per_1k=3, min_charge=1)
    assert price_credits(0, 0, r) == 1  # every successful call costs something
    assert price_credits(1000, 0, r) == 1 and price_credits(1001, 0, r) == 2  # fractions round up
    assert price_credits(500, 500, r) == 2 and price_credits(2000, 1000, r) == 5
    assert price_credits(10, 0, Rates(1, 3, min_charge=0)) == 1  # 0.01 rounds up to 1, not 0
    assert price_credits(0, 0, Rates(1, 3, min_charge=0)) == 0
    with pytest.raises(ValueError):
        Rates(in_per_1k=-1)


def test_a_rate_table_picks_exact_names_then_the_longest_pattern():
    base, small, big, groq = Rates(1, 3), Rates(0.5, 1), Rates(5, 15), Rates(2, 6)
    table = RateTable(
        base, {"llama-3.1-8b": small, "claude-*": Rates(3, 9), "claude-opus-*": big, "groq/*": groq}
    )
    assert table.for_model("llama-3.1-8b", "groq") is small  # an exact name beats a pattern
    assert table.for_model("claude-opus-4", "anthropic") is big  # the longest pattern wins
    assert table.for_model("llama-3.3-70b", "groq") is groq  # provider patterns match too
    assert table.for_model("gpt-4o", "openai") is base
    assert table.for_model(None) is base
    assert rates_for(base, "anything") is base and rates_for(table, "claude-opus-4") is big
    assert price_credits(1000, 1000, table.for_model("claude-opus-4")) == 20


def test_a_rate_table_is_read_from_plain_data():
    base = Rates(1, 3, 2)
    table = RateTable.parse({"gpt-4o": {"in": 2.5, "out": 10}, "x-*": {"min": 5}}, base)
    assert table.by_model["gpt-4o"] == Rates(2.5, 10, 2)  # min comes from the default
    assert table.by_model["x-*"] == Rates(1, 3, 5)
    assert table.default is base
    for bad in ({"m": 3}, {"m": {"in": "2"}}, {"m": {"in": True}}, {"m": {"cost": 1}},
                {"m": {"min": 1.5}}, {"m": {"out": -1}}):  # fmt: skip
        with pytest.raises(ValueError):
            RateTable.parse(bad)


def test_token_estimate():
    assert (
        estimate_tokens("") == 0
        and estimate_tokens("hi") == 1
        and estimate_tokens("x" * 400) == 100
    )


@pytest.fixture
async def db(tmp_path):
    d = Database(URL)
    try:
        await d.ping()
    except Exception:
        pytest.skip("no Postgres at TSP_TEST_DATABASE_URL")
    async with d.session() as s:
        await s.execute(text("DROP TABLE IF EXISTS usage_records, alembic_version CASCADE"))
    app = tmp_path / "migrations"
    (app / "versions").mkdir(parents=True)
    (app / "env.py").write_text("from tsp.db import run_alembic_env\nrun_alembic_env(None)\n")
    (app / "script.py.mako").write_text("")
    await asyncio.to_thread(upgrade, URL, app, modules=["tsp.metering"])
    # Run every test as an ordinary role, as production should: superusers (which the tests connect
    # as) skip row-level security, so a missing scope call would otherwise pass here and fail live.
    async with d.session() as s:
        await s.execute(
            text(
                f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='{APP_ROLE}') "
                f"THEN CREATE ROLE {APP_ROLE} NOLOGIN; END IF; END $$"
            )
        )
        for kind in ("TABLES", "SEQUENCES"):
            await s.execute(text(f"GRANT ALL ON ALL {kind} IN SCHEMA public TO {APP_ROLE}"))

    def as_app_role(conn):
        conn.exec_driver_sql(f"SET LOCAL ROLE {APP_ROLE}")

    event.listen(d.engine.sync_engine, "begin", as_app_role)
    yield d
    event.remove(d.engine.sync_engine, "begin", as_app_role)
    async with d.session() as s:
        await s.execute(text("DROP TABLE IF EXISTS usage_records, alembic_version CASCADE"))
    await d.dispose()


async def test_summary_counts_only_successful_calls_of_one_org(db):
    async with db.session() as s:
        for org, model, tin, tout, credits, status, ms in (
            ("o1", "llama", 100, 200, 3, "ok", 100),
            ("o1", "llama", 50, 50, 1, "ok", 300),
            ("o1", "gpt", 10, 10, 1, "ok", None),
            ("o1", "gpt", 0, 0, 0, "error", 5000),
            ("o1", None, 0, 0, 0, "blocked", None),
            ("o2", "llama", 999, 999, 9, "ok", 1),
        ):
            await record_usage(
                s,
                org_id=org,
                kind="ai.chat",
                model=model,
                units_in=tin,
                units_out=tout,
                credits=credits,
                status=status,
                latency_ms=ms,
            )
        await record_usage(s, org_id="o1", kind="ai.embed", model="e5", units_in=40, credits=1)
    async with db.session() as s:
        got = await summary(s, "o1", 30)
    assert (got["requests"], got["tokens_in"], got["tokens_out"], got["credits"]) == (
        4,
        200,
        260,
        6,
    )
    assert (got["errors"], got["blocked"]) == (1, 1)
    by = {m["model"]: m for m in got["by_model"]}
    assert got["by_model"][0]["model"] == "llama"
    assert by["llama"] == {
        "model": "llama",
        "requests": 2,
        "credits": 4,
        "tokens_in": 150,
        "tokens_out": 250,
        "errors": 0,
        "p50_ms": 200,
        "p95_ms": 290,
    }
    # failed calls count as errors, never in latency; no latency recorded reads None
    assert (by["gpt"]["requests"], by["gpt"]["errors"], by["gpt"]["p95_ms"]) == (1, 1, None)
    assert "unknown" not in by  # the blocked call had no model and is only in "blocked"
    assert got["by_kind"] == [
        {"kind": "ai.chat", "requests": 3, "credits": 5},
        {"kind": "ai.embed", "requests": 1, "credits": 1},
    ]
    (day,) = got["by_day"]
    assert (day["requests"], day["credits"], day["errors"]) == (4, 6, 1)


async def settings(s) -> tuple[str | None, str | None]:
    row = (
        await s.execute(
            text(
                "SELECT current_setting('app.org_id', true), current_setting('app.org_scope', true)"
            )
        )
    ).one()
    return row[0], row[1]


async def test_the_suite_runs_as_a_role_the_policy_binds(db):
    async with db.session() as s:
        who, sup, bypass = (
            await s.execute(
                text(
                    "SELECT current_user, rolsuper, rolbypassrls FROM pg_roles "
                    "WHERE rolname = current_user"
                )
            )
        ).one()
        forced = (
            await s.execute(
                text(
                    "SELECT relrowsecurity AND relforcerowsecurity FROM pg_class "
                    "WHERE relname = 'usage_records'"
                )
            )
        ).scalar_one()
    assert (who, sup, bypass, forced) == (APP_ROLE, False, False, True)


async def test_each_organization_sees_only_its_own_usage(db):
    async with db.session() as s:
        for org in ("o1", "o2"):
            await record_usage(s, org_id=org, kind="ai.chat", credits=1)
    async with db.session() as s:
        count = text("SELECT count(*) FROM usage_records")
        assert (await s.execute(count)).scalar_one() == 0  # no scope: nothing
        await scope_org(s, "o1")
        orgs = (await s.execute(text("SELECT org_id FROM usage_records"))).scalars().all()
        assert orgs == ["o1"]  # a query that forgets its org filter
        await scope_all_orgs(s)
        assert (await s.execute(count)).scalar_one() == 2


async def test_writing_usage_for_another_organization_under_a_scope_is_refused(db):
    async with db.session() as s:
        await scope_org(s, "o1")
        s.add(UsageRecord(org_id="o2", kind="ai.chat"))
        with pytest.raises(DBAPIError, match="row-level security"):
            await s.flush()
        await s.rollback()


async def test_recording_usage_puts_the_callers_scope_back(db):
    """Other modules record usage mid-transaction: the record goes in under its own organization
    and the caller's queries see what they saw before."""
    async with db.session() as s:
        await scope_org(s, "caller-org")
        await record_usage(s, org_id="o1", kind="crawl.page", units_in=1)
        assert await settings(s) == ("caller-org", "")
        await scope_all_orgs(s)
        await record_usage(s, org_id="o2", kind="crawl.page", units_in=1)
        assert (await settings(s))[1] == "all"
    async with db.session() as s:
        await record_usage(s, org_id="o1", kind="crawl.page", units_in=1)  # caller had no scope
        assert await settings(s) in ((None, None), ("", ""))
        since = datetime.now(UTC) - timedelta(hours=1)
        assert await usage_count(s, "o1", "crawl.page", since) == 2
        assert await usage_count(s, "o2", "crawl.page", since) == 1
        assert await usage_count(s, "o1", "ai.chat", since) == 0
