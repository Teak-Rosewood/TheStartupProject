import asyncio
import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from tsp.audit import Actor, AuditLog
from tsp.db import Database, all_orgs_scope, scope_org, upgrade, url_as
from tsp.server import Settings, create_app, db_session
from tsp.support import Policy, Support, Ticket, build_router, build_staff_router

URL = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
APP_URL = url_as(URL, "tsp_suite_app", "suite-test")
AGENT = Actor("agent-1", "support")
T0 = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)


class Clock:
    def __init__(self):
        self.now = T0

    def __call__(self):
        return self.now


@pytest.fixture
async def db(tmp_path):
    d = Database(URL)
    try:
        await d.ping()
    except Exception:
        pytest.skip("no Postgres at TSP_TEST_DATABASE_URL")
    drop = (
        "DROP TABLE IF EXISTS support_messages, support_tickets, audit_log, alembic_version CASCADE"
    )
    async with d.session() as s:
        await s.execute(text("ALTER TABLE IF EXISTS audit_log DISABLE TRIGGER USER"))
        await s.execute(text(drop))
        await s.execute(text("DROP FUNCTION IF EXISTS tsp_audit_log_immutable() CASCADE"))
    app = tmp_path / "migrations"
    (app / "versions").mkdir(parents=True)
    (app / "env.py").write_text("from tsp.db import run_alembic_env\nrun_alembic_env(None)\n")
    (app / "script.py.mako").write_text("")
    await asyncio.to_thread(
        upgrade, URL, app, modules=["tsp.audit", "tsp.support"], app_url=APP_URL
    )
    app_db = Database(APP_URL)
    yield app_db
    await app_db.dispose()
    async with d.session() as s:
        await s.execute(text("ALTER TABLE audit_log DISABLE TRIGGER USER"))
        await s.execute(text(drop))
    await d.dispose()


def test_policy_needs_every_priority():
    with pytest.raises(ValueError, match="needs a target"):
        Policy(first_response={"normal": timedelta(hours=1)})


async def test_ticket_lifecycle(db):
    clock = Clock()
    sup = Support(clock=clock)
    async with db.session() as s:
        t = await sup.open_ticket(s, "o1", "u1", " Cannot log in ", "help", tags=["Login", "login"])
        tid = t.id
        assert t.respond_by == T0 + timedelta(hours=24) and t.tags == ["login"]
        with pytest.raises(ValueError, match="subject"):
            await sup.open_ticket(s, "o1", "u1", "  ", "x")
        with pytest.raises(ValueError, match="priority"):
            await sup.open_ticket(s, "o1", "u1", "x", "y", priority="asap")
    clock.now = T0 + timedelta(hours=2)
    async with db.session() as s:
        await sup.set_priority(s, tid, "urgent", actor=AGENT)
    async with db.session() as s:
        got = (await sup.thread(s, "o1", tid)).ticket
        assert got.respond_by == T0 + timedelta(hours=1)  # re-based on creation time
        assert [x.id for x in await sup.queue(s, overdue=True)] == [tid]
        assert (await sup.stats(s))["overdue"] == 1
        await sup.staff_reply(s, tid, "internal: check logs", actor=AGENT, internal=True)
        await sup.staff_reply(s, tid, "Try resetting", actor=AGENT)
    async with db.session() as s:
        th = await sup.thread(s, "o1", tid)
        assert th.ticket.status == "pending"
        assert th.ticket.first_response_at == T0 + timedelta(hours=2)
        assert [m.kind for m in th.messages] == [
            "customer",
            "staff",
        ]  # note hidden from the customer
        assert [m.kind for m in (await sup.staff_thread(s, tid)).messages] == [
            "customer",
            "note",
            "staff",
        ]
        assert await sup.queue(s, overdue=True) == []
        await sup.customer_reply(s, "o1", tid, "u1", "still broken")
    async with db.session() as s:
        assert (await sup.thread(s, "o1", tid)).ticket.status == "open"  # customer reply reopens
        await sup.set_status(s, tid, "solved", actor=AGENT)
    clock.now += timedelta(days=8)
    async with db.session() as s:
        assert await sup.close_stale_solved(s) == 1
    async with db.session() as s:
        assert (await sup.thread(s, "o1", tid)).ticket.status == "closed"
        with pytest.raises(ValueError, match="closed"):
            await sup.customer_reply(s, "o1", tid, "u1", "hello?")
        with pytest.raises(ValueError, match="closed"):
            await sup.staff_reply(s, tid, "hi", actor=AGENT)
        stats = await sup.stats(s)
        assert stats["by_status"]["closed"] == 1 and stats["mean_first_response_seconds"] == 7200
        actions = (await s.execute(select(AuditLog.action).order_by(AuditLog.id))).scalars().all()
        assert actions == [
            "support.priority",
            "support.note",
            "support.reply",
            "support.status",
        ]


async def test_organizations_cannot_see_each_others_tickets(db):
    sup = Support()
    async with db.session() as s:
        a = await sup.open_ticket(s, "o1", "u1", "mine", "x")
        await sup.open_ticket(s, "o2", "u2", "theirs", "y")
        a_id = a.id
    async with db.session() as s:
        assert [t.subject for t in await sup.list_for_org(s, "o1")] == ["mine"]
        with pytest.raises(LookupError):
            await sup.thread(s, "o2", a_id)  # another organization's ticket id: not found
        await scope_org(s, "o1")  # and the database refuses even a query that forgets the filter
        assert [t.subject for t in (await s.execute(select(Ticket))).scalars()] == ["mine"]
    async with db.session() as s:
        async with all_orgs_scope(s):
            assert len((await s.execute(select(Ticket))).scalars().all()) == 2
        assert sorted(t.subject for t in await sup.queue(s)) == ["mine", "theirs"]


async def test_http_flow(db):
    sup = Support()

    async def member_dep(org_id: str):
        return SimpleNamespace(user_sub="u1", org_id=org_id)

    def org_member(_minimum):
        return member_dep

    async def staff():
        return SimpleNamespace(sub="agent-1")

    app = create_app(Settings(database_url=APP_URL))
    app.include_router(build_router(sup, org_member, db_session), prefix="/api")
    app.include_router(build_staff_router(sup, staff, db_session), prefix="/api")
    with TestClient(app) as c:
        r = c.post("/api/orgs/o1/support/tickets", json={"subject": "Hi", "body": "Help"})
        assert r.status_code == 201 and r.json()["assignee"] is None
        tid = r.json()["id"]
        assert (
            c.post("/api/orgs/o1/support/tickets", json={"subject": "", "body": "x"}).status_code
            == 422
        )
        assert (
            c.put(f"/api/support/tickets/{tid}/assignee", json={"assignee": "agent-1"}).status_code
            == 200
        )
        assert (
            c.post(
                f"/api/support/tickets/{tid}/replies", json={"body": "secret", "internal": True}
            ).status_code
            == 201
        )
        assert (
            c.post(f"/api/support/tickets/{tid}/replies", json={"body": "hello"}).status_code == 201
        )
        mine = c.get(f"/api/orgs/o1/support/tickets/{tid}").json()
        assert [m["body"] for m in mine["messages"]] == ["Help", "hello"]
        assert mine["ticket"]["assignee"] is None and mine["ticket"]["status"] == "pending"
        assert c.get(f"/api/orgs/o2/support/tickets/{tid}").status_code == 404
        assert c.patch(f"/api/support/tickets/{tid}", json={"status": "bogus"}).status_code == 422
        assert (
            c.patch(f"/api/support/tickets/{tid}", json={"status": "solved"}).json()["status"]
            == "solved"
        )
        assert len(c.get(f"/api/support/tickets/{tid}").json()["messages"]) == 3
        assert c.get("/api/support/stats").json()["by_status"]["solved"] == 1
        assert (
            c.get("/api/support/queue", params={"status": "solved"}).json()[0]["assignee"]
            == "agent-1"
        )


async def test_export_and_erasure(db):
    from tsp.support.compliance import register_with_compliance

    registered = {}
    register_with_compliance(
        SimpleNamespace(
            register_exporter=lambda n, f: registered.update(export=f),
            register_eraser=lambda n, f: registered.update(erase=f),
        )
    )
    sup = Support()
    async with db.session() as s:
        mine = await sup.open_ticket(s, "o1", "u1", "my issue", "private words")
        theirs = await sup.open_ticket(s, "o1", "u2", "colleague issue", "hello")
        await sup.customer_reply(s, "o1", theirs.id, "u1", "me too, my email is x@y.z")
        await sup.staff_reply(s, mine.id, "internal", actor=AGENT, internal=True)
        theirs_id = theirs.id
    async with db.session() as s:
        data = await registered["export"](s, "u1")
        assert [t["subject"] for t in data["tickets"]] == ["my issue"]
        assert [m["body"] for m in data["tickets"][0]["messages"]] == ["private words"]  # no notes
    async with db.session() as s:
        await registered["erase"](s, "u1")
    async with db.session() as s:
        assert [t.subject for t in await sup.queue(s)] == ["colleague issue"]
        th = await sup.staff_thread(s, theirs_id)
        assert [(m.author, m.body) for m in th.messages][1] == (
            "erased",
            "[removed at the author's request]",
        )
