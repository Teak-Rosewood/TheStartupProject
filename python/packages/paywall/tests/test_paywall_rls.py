"""Row-level security on the paywall tables (migration paywall_0002). The whole paywall suite runs
as an ordinary role (see conftest), so every other test also proves the paywall scopes itself; these
tests check the isolation itself."""

from datetime import UTC, datetime

import pytest
from paywall_support import APP_ROLE, browser
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from tsp.db import scope_all_orgs, scope_org
from tsp.paywall import Item, register_with_compliance
from tsp.paywall.models import Credit, OfferGrant

TABLES = ("pw_policies", "pw_reads", "pw_gifts", "pw_credits", "pw_unlocks", "pw_offers")


async def count(s, table: str) -> int:
    return (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()


async def activity(pw, db) -> None:
    """The same reader reads, buys credits, unlocks and gifts with each of two publishers."""
    for org in ("org-a", "org-b"):
        it, other = Item(f"{org}-1", org), Item(f"{org}-2", org)
        async with db.session() as s:
            await pw.set_policy(s, org, "weekly", free_items=3, window_days=7)
            d = await pw.check(s, browser(user="u1"), it)
            await pw.record_read(s, browser(user="u1"), it, d)
            await pw.add_credits(s, "u1", org, 2)
            assert await pw.unlock(s, "u1", other)
            await pw.create_gift(s, "u1", it)
            s.add(
                OfferGrant(
                    org_id=org, user_id="u1", rule_code="x", kind="winback", state="granted",
                    granted_at=datetime.now(UTC), expires_at=datetime.now(UTC),
                )
            )  # fmt: skip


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


async def test_every_paywall_table_has_a_forced_policy(db):
    async with db.session() as s:
        rows = (
            await s.execute(
                text(
                    "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                    "WHERE relkind = 'r' AND relname LIKE 'pw\\_%'"
                )
            )
        ).all()
    assert {r[0] for r in rows} == set(TABLES)  # a new paywall table needs a policy too
    assert all(r[1] and r[2] for r in rows)


async def test_each_organization_sees_only_its_own_rows(pw, db):
    await activity(pw, db)
    async with db.session() as s:
        for table in TABLES:
            assert await count(s, table) == 0, table  # no scope: nothing
        await scope_org(s, "org-a")
        for table in TABLES:
            orgs = (await s.execute(text(f"SELECT DISTINCT org_id FROM {table}"))).scalars().all()
            assert orgs == ["org-a"], table  # a query that forgets its org filter
        await scope_all_orgs(s)
        for table in TABLES:
            assert await count(s, table) >= 2, table


async def test_writing_into_another_organization_is_refused(db):
    async with db.session() as s:
        await scope_org(s, "org-a")
        s.add(Credit(user_id="u1", org_id="org-b", balance=100))
        with pytest.raises(DBAPIError, match="row-level security"):
            await s.flush()
        await s.rollback()


async def test_balances_and_gifts_stay_with_their_organization(pw, db):
    await activity(pw, db)
    async with db.session() as s:
        assert await pw.balance(s, "u1", "org-a") == 1  # two bought, one spent
        await pw.add_credits(s, "u1", "org-b", 5)
        assert await pw.balance(s, "u1", "org-a") == 1
        gift = await pw.create_gift(s, "u2", Item("org-b-1", "org-b"))
    async with db.session() as s:  # org-b's gift link does not open org-a's item of that id
        d = await pw.check(s, browser(gift=gift, ip="198.51.100.9"), Item("org-b-1", "org-a"))
        assert d.reason != "gift"
        d = await pw.check(s, browser(gift=gift, ip="198.51.100.9"), Item("org-b-1", "org-b"))
        assert d.reason == "gift"


async def test_purge_and_compliance_cover_every_organization(pw, db):
    await activity(pw, db)

    class Comp:
        def register_exporter(self, n, f):
            self.export = f

        def register_eraser(self, n, f):
            self.erase = f

    c = Comp()
    register_with_compliance(c)
    async with db.session() as s:
        out = await c.export(s, "u1")
        assert {x["org"] for x in out["credits"]} == {"org-a", "org-b"}
        assert {o["org"] for o in out["offers"]} == {"org-a", "org-b"}
        assert len(out["reads"]) == 2 and len(out["unlocked"]) == 2
    async with db.session() as s:
        await scope_all_orgs(s)
        await s.execute(text("UPDATE pw_reads SET at = now() - interval '500 days'"))
    async with db.session() as s:
        assert await pw.purge(s) == 2
    async with db.session() as s:
        await c.erase(s, "u1")
    async with db.session() as s:
        await scope_all_orgs(s)
        for table in ("pw_reads", "pw_credits", "pw_unlocks", "pw_gifts", "pw_offers"):
            assert await count(s, table) == 0, table
