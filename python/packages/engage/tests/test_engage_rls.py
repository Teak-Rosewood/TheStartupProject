"""Row-level security on the engage tables (migration engage_0003). The whole engage suite runs as
an ordinary role (see conftest), so every other test also proves the services scope themselves;
these tests check the isolation itself."""

import uuid
from datetime import timedelta

import pytest
from engage_support import APP_ROLE
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from tsp.db import scope_all_orgs, scope_org
from tsp.engage import Engage, EngageConfig, Point, register_with_compliance

AX = {"x": {"label": "Again?", "min": 0, "max": 10}, "before_required": False}
CFG = EngageConfig(timezone="UTC")
OWN_ORG = (
    "en_polls",
    "en_poll_snapshots",
    "en_receipts",
    "en_streaks",
    "en_points",
    "en_badges",
    "en_onboarding",
    "en_submissions",
    "en_reactions",


    "en_replies",
)
TABLES = (*OWN_ORG, "en_responses")


async def count(s, table: str) -> int:
    return (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()


async def activity(db, clock) -> None:
    """The same reader does everything once with each of two publishers."""
    for org in ("org-a", "org-b"):
        async with db.session() as s:
            e = Engage(s, CFG, clock=clock)
            item = f"{org}-item"
            poll = await e.polls.create(org, item, "scale1d", AX)
            await e.respond_to_poll("u1", poll.id, "before", 3)
            await e.respond_to_poll("u1", poll.id, "after", 6)
            await e.polls.snapshot(poll.id)
            for step in CFG.required_onboarding:
                await e.complete_onboarding("u1", org, step)
            await e.receipts.start("u1", org, item, "v1", expected_seconds=60)
            clock.at += timedelta(seconds=70)
            await e.receipts.ping("u1", item, 70, 1.0, True)
            assert (await e.record_read("u1", org, item)).newly_read
            await e.reactions.react("u1", org, item, "like")
            await scope_org(s, org)
            await s.execute(
                text(
                    "INSERT INTO en_submissions (org_id, item_id, user_id, side, body) "
                    "VALUES (:o, :i, 'u1', 'for', 'A take.')"
                ),
                {"o": org, "i": item},
            )
            await s.execute(
                text(
                    "INSERT INTO en_replies (org_id, item_id, take_id, depth, user_id, body) "
                    "SELECT :o, :i, id, 1, 'u1', 'A reply.' FROM en_submissions WHERE org_id = :o"
                ),
                {"o": org, "i": item},
            )


async def test_the_suite_runs_as_a_role_the_policies_bind(db):
    async with db.session() as s:
        who, sup, bypass = (
            await s.execute(
                text(
                    "SELECT current_user, rolsuper, rolbypassrls FROM pg_roles "
                    "WHERE rolname = current_user"
                )
            )
        ).one()
    assert (who, sup, bypass) == (APP_ROLE, False, False)


async def test_every_engage_table_has_a_forced_policy(db):
    async with db.session() as s:
        rows = (
            await s.execute(
                text(
                    "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                    "WHERE relkind = 'r' AND relname LIKE 'en\\_%'"
                )
            )
        ).all()
    assert {r[0] for r in rows} == set(TABLES)  # a new engage table needs a policy too
    assert all(r[1] and r[2] for r in rows)


async def test_each_organization_sees_only_its_own_rows(db, clock):
    await activity(db, clock)
    async with db.session() as s:
        for table in TABLES:
            assert await count(s, table) == 0, table  # no scope: nothing
        await scope_org(s, "org-a")
        for table in OWN_ORG:
            orgs = (await s.execute(text(f"SELECT DISTINCT org_id FROM {table}"))).scalars().all()
            assert orgs == ["org-a"], table  # a query that forgets its org filter
        assert await count(s, "en_responses") == 2  # answers follow their poll
        await scope_all_orgs(s)
        for table in TABLES:
            assert await count(s, table) >= 2, table


async def test_writing_into_another_organization_is_refused(db):
    async with db.session() as s:
        await scope_org(s, "org-a")
        s.add(Point(user_id="u1", org_id="org-b", reason="read", points=10))
        with pytest.raises(DBAPIError, match="row-level security"):
            await s.flush()
        await s.rollback()


async def test_lookups_by_id_do_not_need_the_organization(db, clock):
    """A poll, a receipt or a take carries its organization, so the services find it and scope to
    it; the reader's own history spans every publisher."""
    await activity(db, clock)
    async with db.session() as s:
        e = Engage(s, CFG, clock=clock)
        polls = await e.polls.history("u1")
        assert len(polls) == 2 and all(p["shift"] == (3.0, None) for p in polls)
        assert len(await e.receipts.history("u1")) == 2
        assert (await e.me("u1", "org-b"))["reads"] == 1
        for p in polls:
            assert (await e.polls.aggregate(uuid.UUID(p["poll_id"])))["n_before"] == 1


async def test_export_and_erasure_cover_every_publisher(db, clock):
    await activity(db, clock)

    class Comp:
        def register_exporter(self, n, f):
            self.export = f

        def register_eraser(self, n, f):
            self.erase = f

    c = Comp()
    register_with_compliance(c)
    async with db.session() as s:
        out = await c.export(s, "u1")
        assert {p["org"] for p in out["points"]} == {"org-a", "org-b"}
        assert (
            len(out["submissions"]) == 2
            and len(out["replies"]) == 2
            and len(out["poll_responses"]) == 4
        )
    async with db.session() as s:
        await c.erase(s, "u1")
    async with db.session() as s:
        await scope_all_orgs(s)
        for table in TABLES:
            if table not in ("en_polls", "en_poll_snapshots"):  # aggregates, not a person's rows
                assert await count(s, table) == 0, table
