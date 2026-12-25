import asyncio
import os

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from tsp.audit import Actor, AuditLog
from tsp.db import Database, upgrade, url_as
from tsp.flags import (
    Flag,
    FlagContext,
    Flags,
    FlagUpdate,
    bucket,
    build_router,
    require_enabled,
    require_not_killed,
)
from tsp.server import Settings, create_app, db_session

URL = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
# An ordinary role that owns nothing, provisioned by ``upgrade`` as in production, so a missing
# grant or a statement only the owner may run fails here instead of live. URL sets up and tears down.
APP_URL = url_as(URL, "tsp_suite_app", "suite-test")
ADMIN = Actor("staff-1", "superadmin")


@pytest.fixture
async def db(tmp_path):
    d = Database(URL)
    try:
        await d.ping()
    except Exception:
        pytest.skip("no Postgres at TSP_TEST_DATABASE_URL")
    drop = "DROP TABLE IF EXISTS flags, flag_exposures, flag_schedules, audit_log, alembic_version CASCADE"
    async with d.session() as s:
        await s.execute(text("ALTER TABLE IF EXISTS audit_log DISABLE TRIGGER USER"))
        await s.execute(text(drop))
        await s.execute(text("DROP FUNCTION IF EXISTS tsp_audit_log_immutable() CASCADE"))
    app = tmp_path / "migrations"
    (app / "versions").mkdir(parents=True)
    (app / "env.py").write_text("from tsp.db import run_alembic_env\nrun_alembic_env(None)\n")
    (app / "script.py.mako").write_text("")
    await asyncio.to_thread(upgrade, URL, app, modules=["tsp.audit", "tsp.flags"], app_url=APP_URL)
    app_db = Database(APP_URL)
    yield app_db
    await app_db.dispose()
    async with d.session() as s:
        await s.execute(text("ALTER TABLE audit_log DISABLE TRIGGER USER"))
        await s.execute(text(drop))
    await d.dispose()


def flag(**kw) -> Flag:
    return Flag(
        key=kw.pop("key", "f"),
        enabled=kw.pop("enabled", True),
        rollout_percent=kw.pop("rollout_percent", 100),
        rules=kw.pop("rules", {}),
    )


def test_evaluation_rules():
    ev = Flags.evaluate
    ctx = FlagContext(user="u1", org="o1", plan="pro")
    assert (
        ev(None, ctx) is False and ev(None, ctx, default=True) is True
    )  # unknown flag: the caller's default
    assert ev(flag(enabled=False), ctx) is False  # master switch beats everything
    assert ev(flag(enabled=False, rules={"users": ["u1"]}), ctx) is False
    assert ev(flag(), ctx) is True
    assert ev(flag(rollout_percent=0), ctx) is False
    assert ev(flag(rollout_percent=0, rules={"users": ["u1"]}), ctx) is True
    assert ev(flag(rollout_percent=0, rules={"orgs": ["o1"]}), ctx) is True
    assert ev(flag(rollout_percent=0, rules={"plans": ["pro"]}), ctx) is True
    assert ev(flag(rollout_percent=0, rules={"plans": ["enterprise"]}), ctx) is False
    assert ev(flag(rules={"deny_orgs": ["o1"]}), ctx) is False  # deny beats a 100% rollout
    assert (
        ev(flag(rules={"deny_users": ["u1"], "users": ["u1"]}), ctx) is False
    )  # and beats an allow
    assert (
        ev(flag(rollout_percent=50), FlagContext()) is False
    )  # a partial rollout needs someone to bucket


def test_rollouts_are_stable_and_only_grow():
    people = [f"user-{i}" for i in range(2000)]
    at = {p: [bucket("new_checkout", p) for _ in range(2)] for p in people}
    assert all(a == b for a, b in at.values())  # the same person always lands in the same bucket
    ten = {p for p in people if bucket("new_checkout", p) < 10}
    thirty = {p for p in people if bucket("new_checkout", p) < 30}
    assert ten <= thirty  # raising 10% to 30% never removes anyone
    assert 140 < len(ten) < 260 and 520 < len(thirty) < 680  # close to 10% and 30% of 2000
    assert {
        p for p in people if bucket("other_flag", p) < 10
    } != ten  # different flags pick different people


async def test_set_audits_validates_and_takes_effect_at_once(db):
    flags = Flags(ttl=3600)
    async with db.session() as s:
        assert await flags.enabled(s, "beta") is False
        await flags.set(
            s, "beta", FlagUpdate(enabled=True), actor=ADMIN, reason="launch to everyone"
        )
        assert (
            await flags.enabled(s, "beta") is True
        )  # this process sees its own change immediately
        with pytest.raises(ValueError, match="flag keys"):
            await flags.set(s, "Bad Key!", FlagUpdate(enabled=True), actor=ADMIN, reason="x")
        with pytest.raises(ValueError, match="between 0 and 100"):
            await flags.set(s, "beta", FlagUpdate(rollout_percent=101), actor=ADMIN, reason="x")
    async with db.session() as s:
        row = (await s.execute(select(AuditLog))).scalar_one()
    assert (row.action, row.actor_sub, row.target_id, row.meta["reason"]) == (
        "flag.changed",
        "staff-1",
        "beta",
        "launch to everyone",
    )


async def test_cache_serves_reads_without_a_query_until_the_ttl_ends(db):
    clock = {"t": 0.0}
    flags = Flags(ttl=30, clock=lambda: clock["t"])
    async with db.session() as s:
        await flags.set(s, "x", FlagUpdate(enabled=True), actor=ADMIN, reason="r")
    other = Flags(ttl=30, clock=lambda: clock["t"])  # a second process
    async with db.session() as s:
        assert await other.enabled(s, "x") is True
        await s.execute(
            text("UPDATE flags SET enabled = false WHERE key = 'x'")
        )  # changed elsewhere
        assert await other.enabled(s, "x") is True  # still cached
        clock["t"] = 31
        assert await other.enabled(s, "x") is False  # TTL passed: sees the change


async def test_kill_switch_and_client_visible_flags(db):
    flags = Flags()
    async with db.session() as s:
        await flags.set(
            s, "kill:checkout", FlagUpdate(enabled=False), actor=ADMIN, reason="prepare"
        )
        assert await flags.killed(s, "checkout") is False
        await flags.set(
            s, "kill:checkout", FlagUpdate(enabled=True), actor=ADMIN, reason="gateway incident"
        )
        assert (
            await flags.killed(s, "checkout") is True and await flags.killed(s, "unknown") is False
        )
        await flags.set(
            s, "dark_mode", FlagUpdate(enabled=True, client_visible=True), actor=ADMIN, reason="r"
        )
        await flags.set(s, "secret_experiment", FlagUpdate(enabled=True), actor=ADMIN, reason="r")
        visible = await flags.client_flags(s, FlagContext(user="u1"))
    assert visible == {"dark_mode": True}  # kill switches and unmarked flags never reach browsers


async def test_http_helpers(db):
    flags = Flags(ttl=0)
    async with db.session() as s:
        await flags.set(s, "kill:search", FlagUpdate(enabled=True), actor=ADMIN, reason="r")
        await flags.set(
            s,
            "beta",
            FlagUpdate(enabled=True, rollout_percent=0, rules={"users": ["u1"]}),
            actor=ADMIN,
            reason="r",
        )

    from types import SimpleNamespace

    async def account():
        return SimpleNamespace(sub="u1")

    app = create_app(Settings(database_url=APP_URL))
    app.include_router(build_router(flags, account, db_session), prefix="/api")

    @app.get("/api/search", dependencies=[Depends(require_not_killed(flags, "search", db_session))])
    async def search():
        return {"ok": True}

    @app.get(
        "/api/unreleased", dependencies=[Depends(require_enabled(flags, "unreleased", db_session))]
    )
    async def unreleased():
        return {"ok": True}

    async def ctx_of():
        return FlagContext(user="u1")

    only_u1 = require_enabled(flags, "beta", db_session, ctx_of)
    no_context = require_enabled(flags, "beta", db_session)

    @app.get("/api/beta", dependencies=[Depends(only_u1)])
    async def beta():
        return {"ok": True}

    @app.get("/api/beta-anon", dependencies=[Depends(no_context)])
    async def beta_anon():
        return {"ok": True}

    with TestClient(app) as c:
        r = c.get("/api/search")
        assert r.status_code == 503 and r.json()["error"]["type"] == "feature_disabled"
        assert c.get("/api/unreleased").status_code == 404
        assert c.get("/api/beta").status_code == 200  # switched on for this person
        assert c.get("/api/beta-anon").status_code == 404
        assert c.get("/api/flags").json() == {}


async def test_partial_rollouts_log_who_was_exposed_to_which_side(db):
    from tsp.flags import FlagExposure

    flags = Flags(ttl=3600)
    async with db.session() as s:
        await flags.set(
            s, "new_checkout", FlagUpdate(enabled=True, rollout_percent=50), actor=ADMIN, reason="r"
        )
        await flags.set(s, "everyone", FlagUpdate(enabled=True), actor=ADMIN, reason="r")
        await flags.set(
            s, "off", FlagUpdate(enabled=False, rollout_percent=50), actor=ADMIN, reason="r"
        )
        people = [f"org-{i}" for i in range(40)]
        results = {}
        for p in people:
            results[p] = await flags.enabled(s, "new_checkout", FlagContext(org=p))
        for p in people[:10]:  # the same people again: counted, not duplicated
            await flags.enabled(s, "new_checkout", FlagContext(org=p))
        await flags.enabled(s, "new_checkout")  # nobody to bucket: not logged
        await flags.enabled(s, "everyone", FlagContext(org="org-1"))  # not a partial rollout
        await flags.enabled(s, "off", FlagContext(org="org-1"))
        assert await flags.flush_exposures(s) == 40
        assert await flags.flush_exposures(s) == 0  # nothing new
    async with db.session() as s:
        summary = await flags.exposure_summary(s, "new_checkout")
        on = sum(results.values())
        assert summary["on"]["subjects"] == on and summary["off"]["subjects"] == 40 - on
        assert summary["on"]["hits"] + summary["off"]["hits"] == 50
        assert 0 < on < 40
        assert await flags.exposure_summary(s, "everyone") == {
            "on": {"subjects": 0, "hits": 0},
            "off": {"subjects": 0, "hits": 0},
        }
        # a later flush adds to the counts and moves last_at
        await flags.enabled(s, "new_checkout", FlagContext(org="org-0"))
        assert await flags.flush_exposures(s) == 1
    async with db.session() as s:
        row = (
            await s.execute(select(FlagExposure).where(FlagExposure.subject == "org-0"))
        ).scalar_one()
        assert row.hits == 3 and row.last_at >= row.first_at


async def test_the_pending_exposure_buffer_is_bounded(db):
    flags = Flags(ttl=3600)
    flags.MAX_PENDING_EXPOSURES = 3
    async with db.session() as s:
        await flags.set(
            s, "f", FlagUpdate(enabled=True, rollout_percent=50), actor=ADMIN, reason="r"
        )
        for i in range(10):
            await flags.enabled(s, "f", FlagContext(user=f"u{i}"))
        assert await flags.flush_exposures(s) == 3


async def test_exposures_are_exported_and_erased_with_the_person(db):
    from types import SimpleNamespace

    from tsp.flags.compliance import register_with_compliance

    reg = {}
    register_with_compliance(
        SimpleNamespace(
            register_exporter=lambda n, f: reg.update(export=f),
            register_eraser=lambda n, f: reg.update(erase=f),
        )
    )
    flags = Flags(ttl=3600)
    async with db.session() as s:
        await flags.set(
            s, "f", FlagUpdate(enabled=True, rollout_percent=50), actor=ADMIN, reason="r"
        )
        await flags.enabled(s, "f", FlagContext(user="u1"))
        await flags.enabled(s, "f", FlagContext(user="u2"))
        await flags.flush_exposures(s)
    async with db.session() as s:
        assert [e["flag"] for e in (await reg["export"](s, "u1"))["flag_exposures"]] == ["f"]
        await reg["erase"](s, "u1")
    async with db.session() as s:
        assert (await reg["export"](s, "u1"))["flag_exposures"] == []
        assert len((await reg["export"](s, "u2"))["flag_exposures"]) == 1


async def test_history_lists_changes_with_who_why_and_what(db):
    from tsp.flags import history

    flags = Flags(ttl=0)
    async with db.session() as s:
        await flags.set(
            s, "h", FlagUpdate(enabled=True, rollout_percent=10), actor=ADMIN, reason="pilot"
        )
        await flags.set(
            s,
            "h",
            FlagUpdate(rollout_percent=50),
            actor=Actor("staff-2", "superadmin"),
            reason="widen",
        )
        await flags.set(s, "other", FlagUpdate(enabled=True), actor=ADMIN, reason="x")
    async with db.session() as s:
        got = await history(s, "h")
        assert [(c.actor, c.reason, c.change) for c in got] == [
            ("staff-2", "widen", {"rollout_percent": 50}),
            ("staff-1", "pilot", {"enabled": True, "rollout_percent": 10}),
        ]
        assert await history(s, "never") == []


async def test_scheduled_changes_apply_once_when_due_and_can_be_cancelled(db):
    from datetime import UTC, datetime, timedelta

    from tsp.flags import apply_due, cancel_scheduled, history, pending_schedules, schedule_change

    flags = Flags(ttl=0)
    t0 = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
    async with db.session() as s:
        await flags.set(s, "launch", FlagUpdate(enabled=False), actor=ADMIN, reason="prep")
        first = await schedule_change(
            flags,
            s,
            "launch",
            FlagUpdate(enabled=True),
            t0 + timedelta(hours=1),
            actor=ADMIN,
            reason="go live",
        )
        stop = await schedule_change(
            flags,
            s,
            "launch",
            FlagUpdate(enabled=False),
            t0 + timedelta(hours=5),
            actor=ADMIN,
            reason="event over",
        )
        dropped = await schedule_change(
            flags,
            s,
            "launch",
            FlagUpdate(rollout_percent=5),
            t0 + timedelta(hours=2),
            actor=ADMIN,
            reason="oops",
        )
        describe = await schedule_change(
            flags,
            s,
            "launch",
            FlagUpdate(description="x"),
            t0 + timedelta(minutes=30),
            actor=ADMIN,
            reason="r",
        )
        with pytest.raises(ValueError, match="between 0 and 100"):
            await schedule_change(
                flags, s, "launch", FlagUpdate(rollout_percent=101), t0, actor=ADMIN, reason="r"
            )
        with pytest.raises(ValueError, match="flag keys"):
            await schedule_change(
                flags, s, "Bad!", FlagUpdate(enabled=True), t0, actor=ADMIN, reason="r"
            )
        with pytest.raises(ValueError, match="nothing"):
            await schedule_change(flags, s, "launch", FlagUpdate(), t0, actor=ADMIN, reason="r")
        with pytest.raises(ValueError, match="time zone"):
            await schedule_change(
                flags,
                s,
                "launch",
                FlagUpdate(enabled=True),
                datetime(2026, 1, 1),
                actor=ADMIN,
                reason="r",
            )
        assert await cancel_scheduled(s, dropped.id, actor=ADMIN) is True
        assert await cancel_scheduled(s, dropped.id, actor=ADMIN) is False
        ids = (first.id, stop.id, describe.id)
    async with db.session() as s:
        assert len(await pending_schedules(s, "launch")) == 3
        assert await apply_due(flags, s, now=t0 + timedelta(minutes=10)) == []  # nothing yet
        assert await apply_due(flags, s, now=t0 + timedelta(hours=1, minutes=1)) == [ids[2], ids[0]]
        assert await flags.enabled(s, "launch") is True
        assert await apply_due(flags, s, now=t0 + timedelta(hours=1, minutes=2)) == []  # only once
        assert await apply_due(flags, s, now=t0 + timedelta(hours=6)) == [ids[1]]
        assert await flags.enabled(s, "launch") is False
        assert await pending_schedules(s) == []
        latest = (await history(s, "launch"))[0]
        assert latest.actor is None and "scheduled by staff-1: event over" == latest.reason
        actions = (await s.execute(select(AuditLog.action))).scalars().all()
        assert actions.count("flag.scheduled") == 4 and "flag.schedule_cancelled" in actions
