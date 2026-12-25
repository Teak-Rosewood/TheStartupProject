import pytest
from sqlalchemy import select
from test_sources import Scripted, add_source, day, items, make_runner
from tsp.audit import Actor, AuditLog
from tsp.sources import RewindError, replay, rewind_cursor
from tsp.sources.models import Cursor
from tsp.sources.models import Item as ItemRow

WHO = Actor("ops", "operator")


async def cursor(owner):
    async with owner.session() as s:
        row = await s.get(Cursor, (1, "things"))
        return row.value if row else None


async def synced(db, owner, store, cache, http, n=4):
    await add_source(owner, strategies=["scrape"])
    runner = make_runner(db, store, cache, http, {"scrape": Scripted(items(n))})
    await runner.sync("demo")
    return runner


async def test_dry_run_shows_the_change_and_writes_nothing(db, owner, store, cache, http):
    await synced(db, owner, store, cache, http)
    before = await cursor(owner)
    plan = await rewind_cursor(
        db, "demo", "things", day(1).isoformat(), actor=WHO, reason="bad parse"
    )
    assert (plan.before, plan.after, plan.applied) == (before, day(1).isoformat(), False)
    assert await cursor(owner) == before
    async with owner.session() as s:
        assert (await s.execute(select(AuditLog))).scalars().all() == []


async def test_apply_moves_the_cursor_and_writes_an_audit_row(db, owner, store, cache, http):
    await synced(db, owner, store, cache, http)
    before = await cursor(owner)
    plan = await rewind_cursor(
        db, "demo", "things", day(1).isoformat(), actor=WHO, reason="bad parse", dry_run=False
    )
    assert plan.applied and await cursor(owner) == day(1).isoformat()
    async with owner.session() as s:
        row = (await s.execute(select(AuditLog))).scalar_one()
    assert (row.action, row.actor_sub, row.target_id) == ("sources.cursor_rewound", "ops", "demo")
    assert row.meta["before"] == before and row.meta["after"] == day(1).isoformat()
    assert row.meta["reason"] == "bad parse" and row.meta["forward"] is False


async def test_forward_moves_a_missing_reason_and_unknown_sources_are_refused(
    db, owner, store, cache, http
):
    await synced(db, owner, store, cache, http)
    late = day(30).isoformat()
    with pytest.raises(RewindError, match="skip items"):
        await rewind_cursor(db, "demo", "things", late, actor=WHO, reason="x", dry_run=False)
    plan = await rewind_cursor(
        db, "demo", "things", late, actor=WHO, reason="x", dry_run=False, allow_forward=True
    )
    assert plan.forward and await cursor(owner) == late
    with pytest.raises(RewindError, match="reason"):
        await rewind_cursor(db, "demo", "things", None, actor=WHO, reason=" ")
    with pytest.raises(RewindError, match="no source"):
        await rewind_cursor(db, "nope", "things", None, actor=WHO, reason="x")


async def test_replay_reads_again_without_duplicates(db, owner, store, cache, http):
    runner = await synced(db, owner, store, cache, http)
    plan, res = await replay(
        runner, "demo", "things", None, actor=WHO, reason="re-read", dry_run=False
    )
    assert plan.applied and (res.items_new, res.items_updated) == (0, 0)  # same content
    async with owner.session() as s:
        assert len((await s.execute(select(ItemRow))).scalars().all()) == 4


async def test_replay_dry_run_leaves_the_cursor_and_items(db, owner, store, cache, http):
    runner = await synced(db, owner, store, cache, http)
    before = await cursor(owner)
    plan, res = await replay(runner, "demo", "things", None, actor=WHO, reason="check")
    assert not plan.applied and await cursor(owner) == before
    assert res.status in ("ok", "partial")
    async with owner.session() as s:
        assert (await s.execute(select(AuditLog))).scalars().all() == []
