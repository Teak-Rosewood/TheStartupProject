from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from tsp.audit import Actor, AuditLog
from tsp.jobs import JobRegistry, Worker
from tsp.notify import (
    Email,
    ReplayRefused,
    TransportError,
    build_staff_router,
    delivery_log,
    list_suppressions,
    register_jobs,
    remove_suppression,
    replay,
    replay_failed,
)

CTX = {"name": "Asha", "cta_url": "https://app.example.com/start"}
STAFF = Actor("staff-1", "staff")


async def queue_and_run(db, notifier, transport, errors, *addrs):
    reg = JobRegistry()
    register_jobs(reg, notifier)
    async with db.session() as s:
        ids = [await notifier.queue(s, a, "welcome", CTX) for a in addrs]
    transport.errors = errors
    await Worker(reg, db).run_once()
    return ids


async def test_the_log_filters_and_pages_without_exposing_the_context(db, notifier, transport):
    bad, ok = await queue_and_run(
        db,
        notifier,
        transport,
        [TransportError("mailbox full", permanent=True)],
        "bad@example.com",
        "ok@example.com",
    )
    async with db.session() as s:
        rows = await delivery_log(s)
        assert {r["to"]: r["status"] for r in rows} == {
            "bad@example.com": "failed",
            "ok@example.com": "sent",
        }
        assert all("context" not in r for r in rows)
        failed = await delivery_log(s, status="failed")
        assert [r["id"] for r in failed] == [bad] and failed[0]["error"] == "mailbox full"
        assert [r["to"] for r in await delivery_log(s, to=" OK@example.com ")] == ["ok@example.com"]
        assert await delivery_log(s, template="receipt") == []
        first = await delivery_log(s, limit=1)
        rest = await delivery_log(s, offset=1)
        assert len(rest) == 1 and rest[0]["id"] != first[0]["id"]
        with pytest.raises(ValueError):
            await delivery_log(s, status="lost")


async def test_a_failed_message_can_be_replayed_once_and_is_then_sent(db, notifier, transport):
    (bad,) = await queue_and_run(
        db,
        notifier,
        transport,
        [TransportError("invalid address", permanent=True)],
        "bad@example.com",
    )
    async with db.session() as s:
        await replay(s, notifier, bad, actor=STAFF)
        with pytest.raises(ReplayRefused):
            await replay(s, notifier, bad)  # queued now: not twice
        assert (await s.get(Email, bad)).status == "queued"
    reg = JobRegistry()
    register_jobs(reg, notifier)
    await Worker(reg, db).run_once()
    async with db.session() as s:
        mail = await s.get(Email, bad)
        assert mail.status == "sent" and mail.error is None
        with pytest.raises(ReplayRefused):
            await replay(s, notifier, bad)  # sent: never again
        with pytest.raises(LookupError):
            await replay(s, notifier, "nope")
        audit = (await s.execute(select(AuditLog.action, AuditLog.actor_sub))).all()
    assert audit == [("email.replay", "staff-1")]
    assert len(transport.sent) == 1


async def test_a_suppressed_recipient_blocks_replay_until_removed(db, notifier, transport):
    async with db.session() as s:
        await notifier.suppress(s, "gone@example.com", "bounce")
    (mid,) = await queue_and_run(db, notifier, transport, [], "gone@example.com")
    async with db.session() as s:
        assert (await s.get(Email, mid)).status == "suppressed"
        with pytest.raises(ReplayRefused):
            await replay(s, notifier, mid)
        assert [x["email"] for x in await list_suppressions(s, reason="bounce")] == [
            "gone@example.com"
        ]
        assert await list_suppressions(s, reason="complaint") == []
        assert [x["email"] for x in await list_suppressions(s, search="GON")] == [
            "gone@example.com"
        ]
        assert await remove_suppression(s, "Gone@example.com", actor=STAFF, note="mailbox fixed")
        assert not await remove_suppression(s, "gone@example.com", actor=STAFF)
        await replay(s, notifier, mid)
    reg = JobRegistry()
    register_jobs(reg, notifier)
    await Worker(reg, db).run_once()
    async with db.session() as s:
        assert (await s.get(Email, mid)).status == "sent"
        note = (
            await s.execute(
                select(AuditLog.meta).where(AuditLog.action == "email.suppression_removed")
            )
        ).scalar_one()
    assert note["was"] == "bounce" and note["note"] == "mailbox fixed"


async def test_replay_failed_after_an_outage_counts_what_it_could_not_send(db, notifier, transport):
    a, b = await queue_and_run(
        db,
        notifier,
        transport,
        [TransportError("down", permanent=True), TransportError("down", permanent=True)],
        "a@example.com",
        "b@example.com",
    )
    async with db.session() as s:
        await notifier.suppress(s, "b@example.com", "complaint")
    async with db.session() as s:
        got = await replay_failed(s, notifier, actor=STAFF)
        assert got == {"replayed": 1, "refused": 1}
        old = await replay_failed(s, notifier, since=datetime.now(UTC) + timedelta(days=1))
        assert old == {"replayed": 0, "refused": 0}


async def test_staff_routes(db, notifier, transport):
    (bad,) = await queue_and_run(
        db, notifier, transport, [TransportError("x", permanent=True)], "bad@example.com"
    )
    async with db.session() as s:
        await notifier.suppress(s, "old@example.com", "complaint")

    async def session():
        async with db.session() as s:
            yield s

    app = FastAPI()
    app.include_router(
        build_staff_router(notifier, lambda: SimpleNamespace(sub="staff-1"), session)
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.get("/staff/email/log?status=failed")
        assert r.status_code == 200 and [x["id"] for x in r.json()] == [bad]
        assert (await c.get("/staff/email/log?status=lost")).status_code == 422
        assert (await c.post("/staff/email/nope/replay")).status_code == 404
        assert (await c.post(f"/staff/email/{bad}/replay")).json() == {"email_id": bad}
        assert (await c.post(f"/staff/email/{bad}/replay")).status_code == 409
        assert (await c.get("/staff/email/suppressions")).json()[0]["email"] == "old@example.com"
        assert (await c.delete("/staff/email/suppressions/old@example.com")).status_code == 204
        assert (await c.delete("/staff/email/suppressions/old@example.com")).status_code == 404
