"""Replies to takes: depth cap, moderation inheritance, eligibility, staff removal, RLS, routes."""

import uuid
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest
from engage_support import ORG
from fastapi import FastAPI
from sqlalchemy import text
from tsp.audit import Actor
from tsp.cms import Principal
from tsp.db import scope_all_orgs, scope_org
from tsp.engage import (
    Blocklist,
    EngageConfig,
    Length,
    Replies,
    ReplyError,
    Submission,
    build_replies_router,
    purge_rejected,
)

CFG = EngageConfig(timezone="UTC", reply_depth=2)
STAFF = Actor("bo", "reviewer")


def mods():
    return [Length(min_chars=3, max_chars=200), Blocklist(["darn"])]


async def take(session, *, status="accepted", org=ORG, item="i1", user="author", side="for"):
    await scope_org(session, org)
    t = Submission(org_id=org, item_id=item, user_id=user, side=side, body="A take.", status=status)
    session.add(t)
    await session.flush()
    return t


@pytest.fixture
def rep(session, clock):
    return Replies(session, CFG, mods(), clock=clock)


async def test_replies_are_off_by_default(session):
    t = await take(session)
    with pytest.raises(ReplyError, match="not switched on"):
        await Replies(session, EngageConfig(timezone="UTC"), mods()).reply(
            "u1", ORG, t.id, "hello there"
        )


async def test_a_thread_nests_and_stops_at_the_depth_cap(session, rep):
    t = await take(session)
    a = await rep.reply("u1", ORG, t.id, "first reply", author_name="Ann")
    b = await rep.reply("u2", ORG, t.id, "answer to first", parent_id=a.id)
    c = await rep.reply("u3", ORG, t.id, "second top reply")
    assert (a.depth, b.depth, c.depth) == (1, 2, 1) and a.status == "accepted"
    with pytest.raises(ReplyError, match="at most 2 deep"):
        await rep.reply("u4", ORG, t.id, "too deep now", parent_id=b.id)
    tree = await rep.thread(ORG, t.id)
    assert [n.reply.id for n in tree] == [a.id, c.id]
    assert [n.reply.id for n in tree[0].children] == [b.id] and tree[1].children == []


async def test_only_an_accepted_take_takes_replies_and_shows_them(session, rep):
    pending = await take(session, status="pending", item="i2")
    with pytest.raises(ReplyError, match="accepted take"):
        await rep.reply("u1", ORG, pending.id, "hello there")
    t = await take(session)
    await rep.reply("u1", ORG, t.id, "hello there")
    t.status = "rejected"  # the take is taken down later (staff review or appeal)
    await session.flush()
    assert await rep.thread(ORG, t.id) == []  # its replies go with it, without touching them
    with pytest.raises(LookupError):
        await rep.reply("u1", ORG, uuid.uuid4(), "hello there")
    with pytest.raises(LookupError):
        await rep.thread("other-org", t.id)


async def test_moderation_is_inherited_by_everything_underneath(session, rep, clock):
    t = await take(session)
    a = await rep.reply("u1", ORG, t.id, "first reply")
    b = await rep.reply("u2", ORG, t.id, "under first", parent_id=a.id)
    keep = await rep.reply("u3", ORG, t.id, "unrelated")
    out = await rep.remove(ORG, a.id, STAFF, "off topic")
    assert (out.status, out.reason) == ("removed", "off topic")
    shown = [n.reply.id for n in await rep.thread(ORG, t.id)]
    assert shown == [keep.id] and b.status == "accepted"  # b is still accepted, but not showing
    with pytest.raises(ReplyError, match="reply that is showing"):
        await rep.reply("u4", ORG, t.id, "into the void", parent_id=b.id)
    with pytest.raises(ReplyError, match="reply that is showing"):
        await rep.reply("u4", ORG, t.id, "into the void", parent_id=a.id)
    assert (await rep.remove(ORG, a.id, STAFF, "again")).reason == "off topic"  # no second audit
    with pytest.raises(LookupError):
        await rep.remove("other-org", a.id, STAFF)


async def test_the_checks_refuse_a_bad_reply_and_only_its_author_sees_why(session, rep):
    t = await take(session)
    short = await rep.reply("u1", ORG, t.id, "no")
    rude = await rep.reply("u1", ORG, t.id, "well darn it")
    assert [r.status for r in (short, rude)] == ["rejected", "rejected"]
    assert "at least 3" in short.reason and "rephrase" in rude.reason
    assert await rep.thread(ORG, t.id) == []
    mine = await rep.mine("u1")
    assert {r.reason for r in mine} == {short.reason, rude.reason}
    with pytest.raises(ReplyError, match="write something"):
        await rep.reply("u1", ORG, t.id, "   ")
    with pytest.raises(ReplyError, match="500 characters"):
        await rep.reply("u1", ORG, t.id, "x" * 501)


async def test_the_reader_must_be_allowed_to_reply(session, clock):
    t = await take(session)
    seen = []

    async def can(user, org, item):
        seen.append((user, org, item))
        return SimpleNamespace(ok=user != "newbie", reasons=["not_read"])

    rep = Replies(session, CFG, mods(), can_reply=can, clock=clock)
    with pytest.raises(ReplyError, match="not allowed yet: not_read"):
        await rep.reply("newbie", ORG, t.id, "hello there")
    assert (await rep.reply("ann", ORG, t.id, "hello there")).status == "accepted"
    assert seen == [("newbie", ORG, "i1"), ("ann", ORG, "i1")]


async def test_deleting_a_take_deletes_its_replies_and_the_retention_job_purges_rejected(
    session, rep, clock
):
    t = await take(session)
    await rep.reply("u1", ORG, t.id, "good reply")
    bad = await rep.reply("u1", ORG, t.id, "no")
    later = clock.at + timedelta(days=100)
    assert await purge_rejected(session, keep_days=90, now=later) == 1
    assert bad.status == "rejected"
    await scope_org(session, ORG)
    await session.delete(t)
    await session.flush()
    n = (await session.execute(text("SELECT count(*) FROM en_replies"))).scalar_one()
    assert n == 0


async def test_organizations_are_apart(session, rep):
    ta = await take(session, org="org-a", item="ia")
    tb = await take(session, org="org-b", item="ib")
    await rep.reply("u1", "org-a", ta.id, "reply in a")
    with pytest.raises(LookupError):
        await rep.reply("u1", "org-a", tb.id, "wrong org")
    await scope_org(session, "org-b")
    assert (await session.execute(text("SELECT count(*) FROM en_replies"))).scalar_one() == 0
    await scope_all_orgs(session)
    assert (await session.execute(text("SELECT count(*) FROM en_replies"))).scalar_one() == 1


async def test_the_routes(db, clock):
    who = {"u": SimpleNamespace(sub="ann"), "p": Principal(ORG, "bo", frozenset({"reviewer"}))}
    limited = {"on": False}

    async def sess():
        async with db.session() as s:
            yield s

    async def allow(sub):
        return not limited["on"]

    def factory(s):
        return Replies(s, CFG, mods(), clock=clock)

    app = FastAPI()
    app.include_router(
        build_replies_router(lambda: who["u"], sess, factory, lambda: who["p"], allow_reply=allow)
    )
    async with db.session() as s:
        t = await take(s)
        tid = str(t.id)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        base = f"/engage/takes/{tid}/replies"
        r1 = await c.post(base, json={"org_id": ORG, "body": "first reply", "author_name": "Ann"})
        assert (
            r1.status_code == 201 and r1.json()["status"] == "accepted" and r1.json()["depth"] == 1
        )
        rid = r1.json()["id"]
        r2 = await c.post(base, json={"org_id": ORG, "body": "second one", "parent_id": rid})
        assert r2.json()["depth"] == 2 and r2.json()["parent_id"] == rid
        deep = await c.post(
            base, json={"org_id": ORG, "body": "too deep", "parent_id": r2.json()["id"]}
        )
        assert deep.status_code == 422 and deep.json()["detail"]["type"] == "reply_refused"
        refused = await c.post(base, json={"org_id": ORG, "body": "no"})
        assert (
            refused.status_code == 201
            and refused.json()["status"] == "rejected"
            and "at least 3" in refused.json()["reason"]
        )
        got = (await c.get(base, params={"org_id": ORG})).json()
        assert got["total"] == 2 and got["max_depth"] == 2
        assert (
            got["replies"][0]["author"] == "Ann"
            and got["replies"][0]["children"][0]["id"] == r2.json()["id"]
        )
        assert got["replies"][0]["reason"] == ""  # reasons are for the author only
        mine = (await c.get("/engage/me/replies")).json()
        assert len(mine) == 3 and {m["status"] for m in mine} == {"accepted", "rejected"}
        limited["on"] = True
        assert (await c.post(base, json={"org_id": ORG, "body": "again please"})).status_code == 429
        limited["on"] = False
        gone = await c.post(f"/engage/staff/replies/{rid}/remove", json={"reason": "spam"})
        assert gone.status_code == 200 and gone.json()["status"] == "removed"
        assert (await c.get(base, params={"org_id": ORG})).json()["total"] == 0
        who["p"] = Principal(ORG, "ed", frozenset({"editor"}))
        assert (await c.post(f"/engage/staff/replies/{rid}/remove", json={})).status_code == 403
        who["p"] = Principal("other", "bo", frozenset({"reviewer"}))
        assert (await c.post(f"/engage/staff/replies/{rid}/remove", json={})).status_code == 404
        assert (await c.get(base, params={"org_id": "nope"})).status_code == 404
