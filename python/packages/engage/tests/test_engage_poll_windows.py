"""Poll windows: scheduling, closing and freezing the result."""

from datetime import timedelta

import httpx
import pytest
from engage_support import ORG
from fastapi import FastAPI
from tsp.cms import Principal
from tsp.engage import PollError, Polls, build_staff_router, register_jobs
from tsp.engage.jobs import close_polls
from tsp.jobs import JobRegistry

AX = {"x": {"label": "Again?", "min": 0, "max": 10}, "before_required": False}


async def answer_all(polls, poll, xs):
    for n, x in enumerate(xs):
        await polls.respond(f"u{n}", poll.id, "before", x)


async def test_a_poll_accepts_answers_only_inside_its_window(session, clock):
    polls = Polls(session, clock=clock, min_k=2)
    p = await polls.create(
        ORG, "pancakes", "scale1d", AX,
        opens_at=clock.at + timedelta(hours=1), closes_at=clock.at + timedelta(hours=3),
    )  # fmt: skip
    with pytest.raises(PollError, match="not open"):
        await polls.respond("u1", p.id, "before", 5)  # not open yet
    clock.at += timedelta(hours=2)
    await polls.respond("u1", p.id, "before", 5)
    clock.at += timedelta(hours=2)
    with pytest.raises(PollError, match="not open"):
        await polls.respond("u2", p.id, "before", 5)  # closed


async def test_the_closing_job_freezes_the_result_and_it_stays_as_it_was(session, clock):
    polls = Polls(session, clock=clock, min_k=2, bins=5)
    p = await polls.create(ORG, "pancakes", "scale1d", AX, closes_at=clock.at + timedelta(hours=1))
    other = await polls.create(ORG, "waffles", "scale1d", AX)  # no closing time: never frozen
    await answer_all(polls, p, [1, 9, 9])
    assert await polls.freeze_due() == 0  # still open
    clock.at += timedelta(hours=2)
    assert await polls.freeze_due() == 1
    assert await polls.freeze_due() == 0  # again: nothing more to do
    frozen = await polls.get(p.id)
    assert frozen.frozen_at == clock.at and frozen.final["n_before"] == 3
    assert frozen.final["before"] == [1, 0, 0, 0, 2]
    # the frozen result is what readers keep getting, even if the answers behind it change
    from sqlalchemy import delete
    from tsp.engage import Response

    await session.execute(delete(Response).where(Response.poll_id == p.id))
    assert (await polls.aggregate(p.id))["before"] == [1, 0, 0, 0, 2]
    assert (await polls.get(other.id)).frozen_at is None
    with pytest.raises(PollError, match="not open"):
        await polls.respond("late", p.id, "before", 3)


async def test_freezing_covers_every_organization_and_keeps_privacy_thresholds(session, clock):
    polls = Polls(session, clock=clock, min_k=5)
    a = await polls.create("org-a", "i", "scale1d", AX, closes_at=clock.at + timedelta(minutes=5))
    b = await polls.create("org-b", "i", "scale1d", AX, closes_at=clock.at + timedelta(minutes=5))
    await answer_all(polls, a, [1, 2])  # too few to show
    clock.at += timedelta(minutes=10)
    assert await polls.freeze_due() == 2
    assert (await polls.get(a.id)).final["before"] is None  # withheld below min_k, and stays so
    assert (await polls.get(b.id)).final["n_before"] == 0


async def test_reschedule_rules(session, clock):
    polls = Polls(session, clock=clock, min_k=2)
    soon, later = clock.at + timedelta(hours=1), clock.at + timedelta(hours=5)
    p = await polls.create(ORG, "i", "scale1d", AX, opens_at=soon, closes_at=later)
    moved = await polls.reschedule(ORG, p.id, opens_at=soon + timedelta(hours=1), closes_at=later)
    assert moved.opens_at == soon + timedelta(hours=1)
    with pytest.raises(PollError, match="close after"):
        await polls.reschedule(ORG, p.id, opens_at=later, closes_at=soon)
    with pytest.raises(LookupError):
        await polls.reschedule("other-org", p.id, opens_at=None, closes_at=None)
    clock.at += timedelta(hours=3)  # it is open now
    with pytest.raises(PollError, match="opening time cannot change"):
        await polls.reschedule(ORG, p.id, opens_at=None, closes_at=later)
    extended = await polls.reschedule(
        ORG, p.id, opens_at=moved.opens_at, closes_at=later + timedelta(hours=2)
    )
    assert extended.closes_at == later + timedelta(hours=2)


async def test_closing_by_hand_freezes_at_once_and_a_frozen_poll_cannot_change(session, clock):
    polls = Polls(session, clock=clock, min_k=1)
    p = await polls.create(ORG, "i", "scale1d", AX)
    await answer_all(polls, p, [4])
    done = await polls.close_now(ORG, p.id)
    assert done.frozen_at == clock.at and done.closes_at == clock.at and done.final["n_before"] == 1
    again = await polls.close_now(ORG, p.id)
    assert again.frozen_at == done.frozen_at  # no change
    with pytest.raises(PollError, match="frozen"):
        await polls.reschedule(ORG, p.id, opens_at=None, closes_at=clock.at + timedelta(days=1))
    with pytest.raises(LookupError):
        await polls.close_now("other-org", p.id)


async def test_the_job_is_scheduled_and_runs(db, clock):
    reg = JobRegistry()
    register_jobs(reg)
    assert "engage.close_polls" in reg.handlers and "engage-close-polls" in reg.schedules
    async with db.session() as s:
        polls = Polls(s, clock=clock, min_k=1)
        await polls.create(ORG, "i", "scale1d", AX, closes_at=clock.at + timedelta(minutes=1))
    clock.at += timedelta(minutes=5)
    async with db.session() as s:
        assert await close_polls(s, min_k=1, now=clock.at) == 1


async def test_http_schedule_and_close(db, clock):
    who = {"p": Principal(ORG, "ed", frozenset({"editor"}))}

    async def sess():
        async with db.session() as s:
            yield s

    app = FastAPI()
    app.include_router(build_staff_router(lambda: who["p"], sess))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        made = await c.post(
            "/engage/staff/polls", json={"item_id": "i", "kind": "scale1d", "axes": AX}
        )
        pid = made.json()["id"]
        sched = await c.put(
            f"/engage/staff/polls/{pid}/schedule",
            json={"opens_at": "2099-01-01T00:00:00Z", "closes_at": "2099-02-01T00:00:00Z"},
        )
        assert sched.status_code == 200 and sched.json()["closes_at"].startswith("2099-02-01")
        bad = await c.put(
            f"/engage/staff/polls/{pid}/schedule",
            json={"opens_at": "2099-02-01T00:00:00Z", "closes_at": "2099-01-01T00:00:00Z"},
        )
        assert bad.status_code == 422
        closed = await c.post(f"/engage/staff/polls/{pid}/close")
        assert closed.status_code == 200 and closed.json()["frozen_at"] is not None
        assert (await c.put(f"/engage/staff/polls/{pid}/schedule", json={})).status_code == 422
        who["p"] = Principal(ORG, "bo", frozenset({"reviewer"}))
        assert (await c.post(f"/engage/staff/polls/{pid}/close")).status_code == 403
        who["p"] = Principal("other", "ed", frozenset({"editor"}))
        assert (await c.post(f"/engage/staff/polls/{pid}/close")).status_code == 404
