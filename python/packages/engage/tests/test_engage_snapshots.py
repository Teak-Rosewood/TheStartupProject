"""Poll snapshots over time: the hourly job, min_k withholding and the public chart route."""

from datetime import timedelta

import httpx
from engage_support import ORG
from tsp.engage import Polls, build_public_router, snapshot_polls
from tsp.engage.config import EngageConfig
from tsp.server import Settings, create_app, db_session

AX = {"x": {"label": "Agree", "min": 0, "max": 10}}


async def answer(db, clock, poll_id, users, phase, x):
    async with db.session() as s:
        polls = Polls(s, clock=clock, min_k=3)
        for i in users:
            await polls.respond(f"u{i}", poll_id, phase, x)


async def test_snapshots_are_hourly_and_withhold_small_crowds(db, clock):
    async with db.session() as s:
        poll = await Polls(s, clock=clock, min_k=3).create(
            ORG, "story", "scale1d", AX, opens_at=clock() - timedelta(hours=1)
        )
    async with db.session() as s:
        assert await snapshot_polls(s, min_k=3, now=clock()) == 0  # nobody has answered
    await answer(db, clock, poll.id, range(2), "before", 4)
    async with db.session() as s:
        assert await snapshot_polls(s, min_k=3, now=clock()) == 1
        (first,) = await Polls(s, clock=clock, min_k=3).snapshots(poll.id)
        assert (first.n_before, first.before) == (2, None)  # two people: nothing shown
    await answer(db, clock, poll.id, range(2, 4), "before", 6)
    clock.at += timedelta(minutes=20)  # same hour: the snapshot is replaced, not added
    async with db.session() as s:
        await snapshot_polls(s, min_k=3, now=clock())
        (same,) = await Polls(s, clock=clock, min_k=3).snapshots(poll.id)
        assert same.at == first.at and same.n_before == 4 and same.before is not None
    clock.at += timedelta(hours=2)
    async with db.session() as s:
        await snapshot_polls(s, min_k=3, now=clock())
        rows = await Polls(s, clock=clock, min_k=3).snapshots(poll.id)
        assert [r.n_before for r in rows] == [4, 4] and rows[0].at < rows[1].at
        assert len(await Polls(s, clock=clock, min_k=3).snapshots(poll.id, limit=1)) == 1


async def test_a_poll_that_closed_long_ago_is_not_snapshotted(db, clock):
    async with db.session() as s:
        poll = await Polls(s, clock=clock, min_k=3).create(
            ORG, "old", "scale1d", AX, opens_at=clock() - timedelta(days=9),
            closes_at=clock() + timedelta(hours=1),
        )  # fmt: skip
    await answer(db, clock, poll.id, range(3), "before", 5)
    async with db.session() as s:
        assert await snapshot_polls(s, min_k=3, now=clock()) == 1
        assert await snapshot_polls(s, min_k=3, now=clock() + timedelta(days=3)) == 0  # long closed


async def test_the_public_route_serves_the_series(db, clock):
    async with db.session() as s:
        poll = await Polls(s, clock=clock, min_k=3).create(ORG, "story", "scale1d", AX)
    await answer(db, clock, poll.id, range(3), "before", 7)
    async with db.session() as s:
        await snapshot_polls(s, min_k=3, now=clock())
    app = create_app(Settings())
    app.state.db = db
    app.include_router(build_public_router(db_session, EngageConfig(min_k=3)))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        got = await c.get(f"/public/engage/polls/{poll.id}/history")
        assert got.status_code == 200 and got.headers["cache-control"] == "public, max-age=300"
        body = got.json()
        assert body["min_k"] == 3 and len(body["snapshots"]) == 1
        snap = body["snapshots"][0]
        assert snap["n_before"] == 3 and sum(snap["before"]) == 3 and snap["after"] is None
        assert (
            await c.get("/public/engage/polls/00000000-0000-0000-0000-000000000000/history")
        ).status_code == 404
        assert (
            await c.get(f"/public/engage/polls/{poll.id}/history", params={"limit": 0})
        ).status_code == 422
