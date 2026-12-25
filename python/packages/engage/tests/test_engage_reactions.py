"""Reader reactions: one per reader per item, only after reading, rate limited."""

from datetime import timedelta

import httpx
import pytest
from engage_support import ORG
from fastapi import FastAPI
from sqlalchemy import select
from tsp.engage import (
    Engage,
    EngageConfig,
    Reaction,
    ReactionError,
    Reactions,
    TooManyReactions,
    build_reactions_router,
)

CFG = EngageConfig(timezone="UTC")


async def read(session, clock, user="u1", item="pancakes"):
    e = Engage(session, CFG, clock=clock)
    await e.receipts.start(user, ORG, item, "v1", expected_seconds=60)
    clock.at += timedelta(seconds=5)


async def test_a_reader_has_one_reaction_and_choosing_again_replaces_or_withdraws_it(
    session, clock
):
    await read(session, clock)
    rx = Reactions(session, CFG.reaction_kinds, clock=clock)
    assert await rx.react("u1", ORG, "pancakes", "like") == "like"
    assert await rx.react("u1", ORG, "pancakes", "sad") == "sad"
    assert await rx.mine("u1", "pancakes") == "sad"
    counts = await rx.counts(ORG, "pancakes")
    assert counts == {"like": 0, "insightful": 0, "surprising": 0, "sad": 1}
    assert await rx.react("u1", ORG, "pancakes", "sad") is None
    assert await rx.mine("u1", "pancakes") is None
    rows = (await session.execute(select(Reaction))).scalars().all()
    assert rows == []


async def test_counts_add_up_across_readers_and_only_for_that_story(session, clock):
    rx = Reactions(session, CFG.reaction_kinds, clock=clock)
    for user, kind in (("a", "like"), ("b", "like"), ("c", "insightful")):
        await read(session, clock, user)
        await rx.react(user, ORG, "pancakes", kind)
    await read(session, clock, "a", "waffles")
    await rx.react("a", ORG, "waffles", "sad")
    assert (await rx.counts(ORG, "pancakes"))["like"] == 2
    assert (await rx.counts(ORG, "waffles"))["sad"] == 1
    assert (await rx.counts("other-org", "pancakes"))["like"] == 0


async def test_abuse_is_refused_unknown_kind_unread_story_wrong_publisher(session, clock):
    rx = Reactions(session, CFG.reaction_kinds, clock=clock)
    with pytest.raises(ReactionError, match="unknown reaction"):
        await rx.react("u1", ORG, "pancakes", "angry")
    with pytest.raises(ReactionError, match="read the story"):
        await rx.react("u1", ORG, "pancakes", "like")  # never served
    await read(session, clock)
    with pytest.raises(ReactionError, match="read the story"):
        await rx.react("u1", "other-org", "pancakes", "like")  # served under another publisher
    open_rx = Reactions(session, CFG.reaction_kinds, need_read=False, clock=clock)
    assert await open_rx.react("u2", ORG, "pancakes", "like") == "like"  # opt-out of the check


async def test_a_limiter_stops_a_flood(session, clock):
    await read(session, clock)
    calls = []

    async def allow(user):
        calls.append(user)
        return len(calls) <= 2

    rx = Reactions(session, CFG.reaction_kinds, clock=clock, allow=allow)
    await rx.react("u1", ORG, "pancakes", "like")
    await rx.react("u1", ORG, "pancakes", "sad")
    with pytest.raises(TooManyReactions):
        await rx.react("u1", ORG, "pancakes", "like")
    assert await rx.mine("u1", "pancakes") == "sad"


async def test_http_set_swap_withdraw_and_public_counts(db, clock):
    class User:
        sub = "u1"

    async def account():
        return User()

    async def sess():
        async with db.session() as s:
            yield s

    app = FastAPI()
    app.include_router(build_reactions_router(account, sess, CFG))
    async with db.session() as s:
        await read(s, clock)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.put("/engage/reactions/pancakes", json={"org_id": ORG, "kind": "like"})
        assert (
            r.status_code == 200 and r.json()["mine"] == "like" and r.json()["counts"]["like"] == 1
        )
        r = await c.put("/engage/reactions/pancakes", json={"org_id": ORG, "kind": "nope"})
        assert r.status_code == 422 and r.json()["detail"]["type"] == "reaction_rejected"
        r = await c.get("/public/engage/reactions/pancakes", params={"org_id": ORG})
        assert r.json() == {
            "counts": {"like": 1, "insightful": 0, "surprising": 0, "sad": 0},
            "mine": None,
        }
        assert "max-age" in r.headers["cache-control"]
        r = await c.get("/engage/reactions/pancakes", params={"org_id": ORG})
        assert r.json()["mine"] == "like"
        r = await c.put("/engage/reactions/pancakes", json={"org_id": ORG, "kind": "like"})
        assert r.json()["mine"] is None and r.json()["counts"]["like"] == 0
