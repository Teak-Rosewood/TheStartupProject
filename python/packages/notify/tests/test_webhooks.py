import asyncio
import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import event, select, text
from tsp.db import Database, scope_org, upgrade
from tsp.jobs import Job, JobRegistry
from tsp.notify import (
    NoSuchDelivery,
    NoSuchEndpoint,
    WebhookDelivery,
    WebhookError,
    Webhooks,
    build_webhooks_router,
    verify_signature,
)
from tsp.notify.webhooks import DELIVER_JOB, PRUNE_JOB

URL = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
TABLES = (
    "webhook_deliveries, webhook_endpoints, emails, email_suppressions, email_preferences, notification_preferences, notification_settings, held_pushes, "
    "device_tokens, notifications, audit_log, jobs, cron_jobs, alembic_version"
)
NOW = datetime(2026, 12, 16, 10, 0, tzinfo=UTC)


async def _drop(d):
    async with d.session() as s:
        await s.execute(text(f"DROP TABLE IF EXISTS {TABLES} CASCADE"))
        await s.execute(text("DROP FUNCTION IF EXISTS tsp_audit_log_immutable() CASCADE"))


@pytest.fixture
async def db(tmp_path):
    d = Database(URL, pool_size=5)
    try:
        await d.ping()
    except Exception:
        pytest.skip("no Postgres at TSP_TEST_DATABASE_URL")
    await _drop(d)
    app = tmp_path / "migrations"
    (app / "versions").mkdir(parents=True)
    (app / "env.py").write_text("from tsp.db import run_alembic_env\nrun_alembic_env(None)\n")
    (app / "script.py.mako").write_text("")
    await asyncio.to_thread(upgrade, URL, app, modules=["tsp.jobs", "tsp.audit", "tsp.notify"])
    yield d
    await _drop(d)
    await d.dispose()


APP_ROLE = "tsp_notify_app"  # an ordinary role, so row-level security binds as in production


@pytest.fixture(autouse=True)
async def as_app_role(db):
    """Every transaction runs as an ordinary role: the superuser the tests connect as skips the
    policies, so a missing organization scope would otherwise pass here and fail live."""
    async with db.session() as s:
        await s.execute(
            text(
                f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='{APP_ROLE}') "
                f"THEN CREATE ROLE {APP_ROLE} NOLOGIN; END IF; END $$"
            )
        )
        for kind in ("TABLES", "SEQUENCES"):
            await s.execute(text(f"GRANT ALL ON ALL {kind} IN SCHEMA public TO {APP_ROLE}"))

    def switch(conn) -> None:
        conn.exec_driver_sql(f"SET LOCAL ROLE {APP_ROLE}")

    event.listen(db.engine.sync_engine, "begin", switch)
    yield
    event.remove(db.engine.sync_engine, "begin", switch)


@dataclass
class Target:
    url: str
    scheme: str
    host: str
    port: int
    ip: str


async def guard(url):
    if "internal" in url:
        raise ValueError("resolves to a private address")
    host = httpx.URL(url).host
    return Target(url=url, scheme="https", host=host, port=443, ip="93.184.216.34")


class Receiver:
    """An httpx transport that records requests and answers with the queued statuses."""

    def __init__(self, *statuses):
        self.statuses = list(statuses) or [200]
        self.requests: list[httpx.Request] = []

    def __call__(self, request):
        self.requests.append(request)
        status = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
        return httpx.Response(status, text="ok" if status < 300 else "nope")


def hooks(receiver=None, clock=None, **kw):
    client = httpx.AsyncClient(transport=httpx.MockTransport(receiver or Receiver()))
    return Webhooks(guard, client=client, clock=clock or (lambda: NOW), **kw)


async def test_endpoint_needs_https_a_known_event_and_a_public_address(db):
    w = hooks(events=["invoice.paid", "document.indexed"])
    async with db.session() as s:
        ep, secret = await w.add_endpoint(
            s, "org-a", "https://hooks.example.com/in", ["invoice.paid"]
        )
        assert secret.startswith("whsec_") and ep.secret == secret
        for url, events, why in [
            ("http://hooks.example.com/in", ["invoice.paid"], "https"),
            ("https://internal.example.com/in", ["invoice.paid"], "not allowed"),
            ("https://hooks.example.com/in", ["nope.event"], "unknown event"),
            ("https://hooks.example.com/in", ["Bad Name"], "not an event name"),
            ("https://hooks.example.com/in", [" "], "at least one"),
        ]:
            with pytest.raises(WebhookError, match=why):
                await w.add_endpoint(s, "org-a", url, events)
    w2 = hooks(max_endpoints=1)
    async with db.session() as s:
        with pytest.raises(WebhookError, match="at most 1"):
            await w2.add_endpoint(s, "org-a", "https://b.example.com/", ["*"])
        assert [e.url for e in await w2.list_endpoints(s, "org-a")] == [
            "https://hooks.example.com/in"
        ]
        assert await w2.list_endpoints(s, "org-b") == []


async def test_emit_queues_one_delivery_per_subscribed_endpoint_and_keeps_the_callers_scope(db):
    w = hooks()
    async with db.session() as s:
        paid, _ = await w.add_endpoint(s, "org-a", "https://a.example.com/", ["invoice.paid"])
        every, _ = await w.add_endpoint(s, "org-a", "https://b.example.com/", ["*"])
        await w.add_endpoint(s, "org-a", "https://c.example.com/", ["document.indexed"])
        await w.add_endpoint(s, "org-b", "https://d.example.com/", ["*"])
    async with db.session() as s:
        await scope_org(s, "someone-else")
        ids = await w.emit(s, "org-a", "invoice.paid", {"invoice": "INV-1"})
        scope = (await s.execute(text("SELECT current_setting('app.org_id', true)"))).scalar()
        assert scope == "someone-else"
    assert len(ids) == 2
    async with db.session() as s:
        await scope_org(s, "org-a")
        rows = (
            await s.scalars(select(WebhookDelivery).order_by(WebhookDelivery.endpoint_id))
        ).all()
        assert {r.endpoint_id for r in rows} == {paid.id, every.id}
        assert all(r.status == "pending" and r.org_id == "org-a" for r in rows)
        payload = rows[0].payload
        assert payload["type"] == "invoice.paid" and payload["data"] == {"invoice": "INV-1"}
        assert payload["id"] == rows[0].id and payload["org_id"] == "org-a"
        jobs = (await s.scalars(select(Job).where(Job.name == DELIVER_JOB))).all()
        assert sorted(j.payload["delivery_id"] for j in jobs) == sorted(ids)
        assert await w.emit(s, "org-c", "invoice.paid", {}) == []


async def test_delivery_is_signed_and_connects_to_the_checked_address(db):
    rx = Receiver(200)
    w = hooks(rx)
    async with db.session() as s:
        ep, secret = await w.add_endpoint(s, "org-a", "https://hooks.example.com/in?x=1", ["*"])
        [did] = await w.emit(s, "org-a", "invoice.paid", {"amount": 1180})
    async with db.session() as s:
        assert await w.deliver(s, did) == "delivered"
    [req] = rx.requests
    assert req.url.host == "93.184.216.34" and req.url.path == "/in" and req.url.query == b"x=1"
    assert req.headers["host"] == "hooks.example.com"
    assert req.extensions["sni_hostname"] == "hooks.example.com"
    assert req.headers["webhook-id"] == did and req.headers["webhook-event"] == "invoice.paid"
    body = req.content
    assert json.loads(body)["data"] == {"amount": 1180}
    sig = req.headers["webhook-signature"]
    assert verify_signature(secret, sig, body, now=NOW.timestamp())
    assert not verify_signature(secret, sig, body + b" ", now=NOW.timestamp())
    assert not verify_signature("whsec_other", sig, body, now=NOW.timestamp())
    assert not verify_signature(secret, sig, body, now=NOW.timestamp() + 301)
    async with db.session() as s:
        await scope_org(s, "org-a")
        d = await s.get(WebhookDelivery, did)
        assert d.attempts == 1 and d.last_status == 200 and d.delivered_at == NOW
        assert await w.deliver(s, did) is None  # delivered once only
    assert len(rx.requests) == 1


async def test_failures_retry_on_the_schedule_then_give_up(db):
    rx = Receiver(500)
    w = hooks(rx, retry_after=(60, 300))
    async with db.session() as s:
        await w.add_endpoint(s, "org-a", "https://hooks.example.com/in", ["*"])
        [did] = await w.emit(s, "org-a", "invoice.paid", {})
    async with db.session() as s:
        assert await w.deliver(s, did) == "pending"
        d = await s.get(WebhookDelivery, did)
        assert d.last_status == 500 and d.last_error.startswith("HTTP 500")
        assert d.next_attempt_at == NOW + timedelta(seconds=60)
        retry = (await s.scalars(select(Job).where(Job.unique_key == f"webhook:{did}:1"))).one()
        assert retry.run_at == NOW + timedelta(seconds=60)
    async with db.session() as s:
        assert await w.deliver(s, did) == "pending"
        assert (await s.get(WebhookDelivery, did)).next_attempt_at == NOW + timedelta(seconds=300)
    async with db.session() as s:
        assert await w.deliver(s, did) == "failed"
        d = await s.get(WebhookDelivery, did)
        assert d.attempts == 3 and d.next_attempt_at is None
    assert len(rx.requests) == 3


async def test_a_refused_address_or_network_error_counts_as_a_failed_attempt(db):
    def boom(request):
        raise httpx.ConnectError("connection refused")

    w = Webhooks(guard, client=httpx.AsyncClient(transport=httpx.MockTransport(boom)),
                 clock=lambda: NOW)  # fmt: skip
    async with db.session() as s:
        await w.add_endpoint(s, "org-a", "https://hooks.example.com/in", ["*"])
        [did] = await w.emit(s, "org-a", "invoice.paid", {})
    async with db.session() as s:
        assert await w.deliver(s, did) == "pending"
        d = await s.get(WebhookDelivery, did)
        assert d.last_status is None and d.last_error.startswith("ConnectError")


async def test_rotation_signs_with_both_secrets_for_a_day(db):
    rx = Receiver(200)
    clock = {"now": NOW}
    w = hooks(rx, clock=lambda: clock["now"])
    async with db.session() as s:
        ep, old = await w.add_endpoint(s, "org-a", "https://hooks.example.com/in", ["*"])
        new = await w.rotate_secret(s, "org-a", ep.id)
        assert new != old
        first = await w.send_test(s, "org-a", ep.id)
    async with db.session() as s:
        await w.deliver(s, first)
    sig, body = rx.requests[0].headers["webhook-signature"], rx.requests[0].content
    assert json.loads(body)["type"] == "webhook.test"
    assert sig.count("v1=") == 2
    assert verify_signature(old, sig, body, now=NOW.timestamp())
    assert verify_signature(new, sig, body, now=NOW.timestamp())
    clock["now"] = NOW + timedelta(hours=25)
    async with db.session() as s:
        later = await w.send_test(s, "org-a", ep.id)
    async with db.session() as s:
        await w.deliver(s, later)
    sig, body = rx.requests[1].headers["webhook-signature"], rx.requests[1].content
    assert sig.count("v1=") == 1
    assert verify_signature(new, sig, body, now=clock["now"].timestamp())
    assert not verify_signature(old, sig, body, now=clock["now"].timestamp())


async def test_removing_an_endpoint_drops_its_pending_deliveries(db):
    rx = Receiver(200)
    w = hooks(rx)
    async with db.session() as s:
        ep, _ = await w.add_endpoint(s, "org-a", "https://hooks.example.com/in", ["*"])
        [did] = await w.emit(s, "org-a", "invoice.paid", {})
        with pytest.raises(NoSuchEndpoint):
            await w.remove_endpoint(s, "org-b", ep.id)
        await w.remove_endpoint(s, "org-a", ep.id)
    async with db.session() as s:
        assert await w.deliver(s, did) is None
        assert await s.get(WebhookDelivery, did) is None
    assert rx.requests == []


async def test_admin_routes_manage_endpoints_and_audit_the_changes(db):
    rx = Receiver(200)
    w = hooks(rx, events=["invoice.paid"])

    class Member:
        user_sub = "user-1"

    def org_member(minimum):
        assert minimum == "admin"

        async def dep(org_id: str):
            return Member()

        return dep

    async def session():
        async with db.session() as s:
            yield s

    app = FastAPI()
    app.include_router(build_webhooks_router(w, org_member, session))
    t = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
    r = await t.post("/orgs/org-a/webhooks", json={"url": "https://hooks.example.com/in",
                                                   "events": ["invoice.paid"]})  # fmt: skip
    assert r.status_code == 201, r.text
    created = r.json()
    assert (
        created["secret"].startswith("whsec_") and created["secret_hint"] == created["secret"][-4:]
    )
    bad = await t.post(
        "/orgs/org-a/webhooks", json={"url": "https://x.example.com/", "events": ["x"]}
    )
    assert bad.status_code == 400 and bad.json()["detail"]["type"] == "invalid_webhook"
    listed = (await t.get("/orgs/org-a/webhooks")).json()
    assert [e["id"] for e in listed] == [created["id"]] and "secret" not in listed[0]
    assert (await t.get("/orgs/org-a/webhooks/events")).json() == {
        "events": ["invoice.paid", "webhook.test"]
    }
    queued = await t.post(f"/orgs/org-a/webhooks/{created['id']}/test")
    assert queued.status_code == 202
    rows = (await t.get("/orgs/org-a/webhook-deliveries")).json()
    assert rows[0]["id"] == queued.json()["delivery_id"] and rows[0]["status"] == "pending"
    off = (await t.post(f"/orgs/org-a/webhooks/{created['id']}/disable")).json()
    assert off["disabled_reason"] == "turned off by an admin"
    on = (await t.post(f"/orgs/org-a/webhooks/{created['id']}/enable")).json()
    assert on["disabled_at"] is None
    rotated = (await t.post(f"/orgs/org-a/webhooks/{created['id']}/rotate")).json()["secret"]
    assert rotated != created["secret"]
    assert (await t.delete(f"/orgs/org-b/webhooks/{created['id']}")).status_code == 404
    assert (await t.delete(f"/orgs/org-a/webhooks/{created['id']}")).status_code == 204
    assert (await t.get("/orgs/org-a/webhooks")).json() == []
    async with db.session() as s:
        actions = (
            await s.execute(text("SELECT action, actor_sub FROM audit_log ORDER BY id"))
        ).all()
    assert [a for a, _ in actions] == [
        "webhook.added",
        "webhook.disabled",
        "webhook.enabled",
        "webhook.secret_rotated",
        "webhook.removed",
    ]
    assert {sub for _, sub in actions} == {"user-1"}


async def test_a_failed_delivery_can_be_resent_with_the_same_event_id(db):
    rx = Receiver(500, 500, 204)
    w = hooks(rx, retry_after=(60,))
    async with db.session() as s:
        await w.add_endpoint(s, "org-a", "https://hooks.example.com/in", ["*"])
        [did] = await w.emit(s, "org-a", "invoice.paid", {"number": "7"})
    for _ in range(2):
        async with db.session() as s:
            await w.deliver(s, did)
    async with db.session() as s:
        with pytest.raises(NoSuchDelivery):
            await w.resend(s, "org-b", did)
        with pytest.raises(NoSuchDelivery):
            await w.resend(s, "org-a", "no-such-id")
        again = await w.resend(s, "org-a", did)
    async with db.session() as s:
        assert await w.deliver(s, again) == "delivered"
        old, new = await s.get(WebhookDelivery, did), await s.get(WebhookDelivery, again)
        assert old.status == "failed" and new.payload == old.payload and new.event == old.event
        with pytest.raises(WebhookError, match="only failed"):
            await w.resend(s, "org-a", again)
    first, _, resent = rx.requests
    assert first.headers["webhook-id"] == resent.headers["webhook-id"] == did
    assert first.content == resent.content


async def test_admins_resend_failed_deliveries_through_the_route(db):
    w = hooks(Receiver(500), retry_after=())

    class Member:
        user_sub = "user-1"

    def org_member(minimum):
        async def dep(org_id: str):
            return Member()

        return dep

    async def session():
        async with db.session() as s:
            yield s

    async with db.session() as s:
        ep, _ = await w.add_endpoint(s, "org-a", "https://hooks.example.com/in", ["*"])
        did = await w.send_test(s, "org-a", ep.id)
    async with db.session() as s:
        assert await w.deliver(s, did) == "failed"
    app = FastAPI()
    app.include_router(build_webhooks_router(w, org_member, session))
    t = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
    r = await t.post(f"/orgs/org-a/webhook-deliveries/{did}/resend")
    assert r.status_code == 202, r.text
    rows = (await t.get("/orgs/org-a/webhook-deliveries")).json()
    assert {x["event_id"] for x in rows} == {did} and len(rows) == 2
    again = await t.post(f"/orgs/org-a/webhook-deliveries/{r.json()['delivery_id']}/resend")
    assert again.status_code == 400
    assert (await t.post("/orgs/org-a/webhook-deliveries/nope/resend")).status_code == 404
    async with db.session() as s:
        actions = (await s.execute(text("SELECT action FROM audit_log"))).scalars().all()
    assert actions == ["webhook.resent"]


async def test_an_endpoint_that_keeps_failing_is_turned_off_until_an_admin_turns_it_on(db):
    rx = Receiver(500)
    told = []

    async def on_disabled(s, ep):
        told.append((ep.id, ep.disabled_reason))

    w = hooks(rx, retry_after=(), disable_after=2, on_disabled=on_disabled)
    async with db.session() as s:
        ep, _ = await w.add_endpoint(s, "org-a", "https://hooks.example.com/in", ["*"])
        first, second, third = [
            (await w.emit(s, "org-a", "invoice.paid", {"n": n}))[0] for n in range(3)
        ]
    async with db.session() as s:
        assert await w.deliver(s, first) == "failed"
        assert (await s.get(type(ep), ep.id)).disabled_at is None  # one failure is not enough
    async with db.session() as s:
        assert await w.deliver(s, second) == "failed"
    assert told == [(ep.id, "2 deliveries in a row failed")]
    async with db.session() as s:
        assert await w.deliver(s, third) == "failed"  # waiting deliveries fail without a request
        assert (await s.get(WebhookDelivery, third)).last_error == "the endpoint is turned off"
        assert await w.emit(s, "org-a", "invoice.paid", {}) == []  # no new events
        test = await w.send_test(s, "org-a", ep.id)  # a test still goes
    assert len(rx.requests) == 2
    rx.statuses = [204]
    async with db.session() as s:
        assert await w.deliver(s, test) == "delivered"
        on = await w.set_enabled(s, "org-a", ep.id, True)
        assert on.disabled_at is None and on.failures == 0
        assert len(await w.emit(s, "org-a", "invoice.paid", {})) == 1
        off = await w.set_enabled(s, "org-a", ep.id, False)
        assert off.disabled_reason == "turned off by an admin"
        with pytest.raises(NoSuchEndpoint):
            await w.set_enabled(s, "org-b", ep.id, True)


async def test_a_delivered_event_resets_the_failure_count_and_tests_never_count(db):
    rx = Receiver(500)
    w = hooks(rx, retry_after=(), disable_after=2)
    async with db.session() as s:
        ep, _ = await w.add_endpoint(s, "org-a", "https://hooks.example.com/in", ["*"])
        ids = [(await w.emit(s, "org-a", "invoice.paid", {}))[0] for _ in range(2)]
        tests = [await w.send_test(s, "org-a", ep.id) for _ in range(3)]
    for t in tests:
        async with db.session() as s:
            assert await w.deliver(s, t) == "failed"
    async with db.session() as s:
        await w.deliver(s, ids[0])
        assert (await s.get(type(ep), ep.id)).failures == 1
    rx.statuses = [204]
    async with db.session() as s:
        assert await w.deliver(s, ids[1]) == "delivered"
        got = await s.get(type(ep), ep.id)
        assert got.failures == 0 and got.disabled_at is None


async def test_prune_keeps_pending_and_recent_deliveries(db):
    clock = {"now": NOW}
    w = hooks(Receiver(200), clock=lambda: clock["now"])
    async with db.session() as s:
        await w.add_endpoint(s, "org-a", "https://hooks.example.com/in", ["*"])
        [old] = await w.emit(s, "org-a", "invoice.paid", {})
        [waiting] = await w.emit(s, "org-a", "invoice.paid", {})
    async with db.session() as s:
        await w.deliver(s, old)
        await scope_org(s, "org-a")
        await s.execute(
            text("UPDATE webhook_deliveries SET created_at = :t"), {"t": NOW - timedelta(days=31)}
        )
    async with db.session() as s:
        assert await w.prune(s) == 1
    async with db.session() as s:
        await scope_org(s, "org-a")
        assert await s.get(WebhookDelivery, old) is None
        assert (await s.get(WebhookDelivery, waiting)).status == "pending"
    reg = JobRegistry()
    w.register_jobs(reg)
    assert set(reg.handlers) == {DELIVER_JOB, PRUNE_JOB} and "notify-webhook-prune" in reg.schedules


async def test_deliveries_filter_by_status_and_event_and_page_back(db):
    w = hooks(Receiver(500), retry_after=())

    class Member:
        user_sub = "user-1"

    def org_member(minimum):
        async def dep(org_id: str):
            return Member()

        return dep

    async def session():
        async with db.session() as s:
            yield s

    ids = []
    async with db.session() as s:
        ep, _ = await w.add_endpoint(s, "org-a", "https://hooks.example.com/in", ["*"])
        other, _ = await w.add_endpoint(s, "org-b", "https://hooks.example.com/b", ["*"])
        await w.send_test(s, "org-b", other.id)
    for _ in range(5):  # one transaction each, so each has its own created_at
        async with db.session() as s:
            ids.append(await w.send_test(s, "org-a", ep.id))
    async with db.session() as s:
        assert await w.deliver(s, ids[0]) == "failed"
    async with db.session() as s:
        await w.emit(s, "org-a", "invoice.paid", {"n": 1})
    app = FastAPI()
    app.include_router(build_webhooks_router(w, org_member, session))
    t = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")

    def got(r):
        assert r.status_code == 200, r.text
        return [x["id"] for x in r.json()]

    assert got(await t.get("/orgs/org-a/webhook-deliveries", params={"status": "failed"})) == [
        ids[0]
    ]
    paid = got(await t.get("/orgs/org-a/webhook-deliveries", params={"event": "invoice.paid"}))
    assert len(paid) == 1 and paid[0] not in ids
    tests = {"event": "webhook.test"}
    first = got(await t.get("/orgs/org-a/webhook-deliveries", params={**tests, "limit": 2}))
    assert first == [ids[4], ids[3]]
    page = got(
        await t.get(
            "/orgs/org-a/webhook-deliveries", params={**tests, "limit": 2, "before": first[-1]}
        )
    )
    assert page == [ids[2], ids[1]]
    last = got(await t.get("/orgs/org-a/webhook-deliveries", params={**tests, "before": page[-1]}))
    assert last == [ids[0]]
    assert got(await t.get("/orgs/org-a/webhook-deliveries", params={"before": "nope"})) == []
    async with db.session() as s:  # another organization's delivery is not a place to page from
        theirs = (await w.list_deliveries(s, "org-b"))[0].id
    assert got(await t.get("/orgs/org-a/webhook-deliveries", params={"before": theirs})) == []
    bad = await t.get("/orgs/org-a/webhook-deliveries", params={"status": "lost"})
    assert bad.status_code == 400


async def test_one_organization_cannot_see_or_change_anothers_webhooks(db):
    w = hooks(Receiver(500), retry_after=())
    async with db.session() as s:
        ep, _ = await w.add_endpoint(s, "org-a", "https://hooks.example.com/a", ["*"])
        did = await w.send_test(s, "org-a", ep.id)
    async with db.session() as s:
        assert await w.deliver(s, did) == "failed"  # the job finds its row without a scope
    async with db.session() as s:
        assert await w.list_endpoints(s, "org-b") == []
        assert await w.list_deliveries(s, "org-b") == []
        assert await w.emit(s, "org-b", "invoice.paid", {}) == []
        for attempt in (
            w.remove_endpoint(s, "org-b", ep.id),
            w.rotate_secret(s, "org-b", ep.id),
            w.set_enabled(s, "org-b", ep.id, False),
            w.send_test(s, "org-b", ep.id),
        ):
            with pytest.raises(NoSuchEndpoint):
                await attempt
        with pytest.raises(NoSuchDelivery):
            await w.resend(s, "org-b", did)
    async with db.session() as s:  # nothing scoped: the policies hide every row
        assert (await s.execute(text("SELECT count(*) FROM webhook_endpoints"))).scalar() == 0
        assert (await s.execute(text("SELECT count(*) FROM webhook_deliveries"))).scalar() == 0
        with pytest.raises(Exception, match="row-level security"):
            await s.execute(
                text(
                    "INSERT INTO webhook_endpoints (id, org_id, url, events, secret) "
                    "VALUES ('x', 'org-b', 'https://x.example.com/', '{}', 's')"
                )
            )
    async with db.session() as s:
        await scope_org(s, "org-a")
        got = await s.get(type(ep), ep.id)
        assert got.disabled_at is None and len(await w.list_deliveries(s, "org-a")) == 1
