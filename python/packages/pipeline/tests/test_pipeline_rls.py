"""Row-level security on runs, steps and events (migration pipeline_0003). The whole pipeline suite
runs as an ordinary role (see conftest), so every other test also proves the runner scopes itself;
these tests check the isolation itself."""

import pytest
from pipeline_support import APP_ROLE
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from tsp.db import scope_all_orgs, scope_org
from tsp.pipeline import Run, Workflow

TABLES = ("pl_runs", "pl_steps", "pl_events")


async def count(s, table: str) -> int:
    return (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()


def two_steps(seen: list) -> Workflow:
    wf = Workflow("rls", version=1)

    @wf.step("look")
    async def look(ctx, inp):
        # A step function runs scoped to its run's organization.
        orgs = (await ctx.session.execute(text("SELECT org_id FROM pl_runs"))).scalars().all()
        seen.append((ctx.org_id, sorted(set(orgs))))
        return {"n": inp["n"]}

    @wf.step("approve", after=["look"], kind="human")
    async def approve(ctx, inp):
        return inp

    return wf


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
        rows = (
            await s.execute(
                text(
                    "SELECT relname FROM pg_class WHERE relkind = 'r' AND relname LIKE 'pl\\_%' "
                    "AND relrowsecurity AND relforcerowsecurity"
                )
            )
        ).scalars()
        forced = set(rows)
    assert (who, sup, bypass) == (APP_ROLE, False, False)
    assert forced == set(TABLES)  # prompts and eval runs are shared and stay open


async def test_runs_are_isolated_and_steps_run_in_their_runs_organization(db, make):
    seen: list = []
    h = make([two_steps(seen)])
    wf = h.runner.workflows["rls"]
    a = await h.runner.start("org-a", wf, {"n": 1})
    b = await h.runner.start("org-b", wf, {"n": 2})
    await h.drain()
    assert sorted(seen) == [("org-a", ["org-a"]), ("org-b", ["org-b"])]

    async with db.session() as s:
        for table in TABLES:
            assert await count(s, table) == 0, table  # no scope: nothing
        await scope_all_orgs(s)
        everything = {t: await count(s, t) for t in TABLES}
        await scope_org(s, "org-a")
        orgs = (await s.execute(text("SELECT org_id FROM pl_runs"))).scalars().all()
        assert orgs == ["org-a"]
        for table in ("pl_steps", "pl_events"):  # steps and events follow their run
            assert await count(s, table) == everything[table] // 2, table

    # Resuming and cancelling find the run by id in any organization.
    await h.runner.resume(a, "approve", {"ok": True})
    await h.runner.cancel(b)
    await h.drain()
    async with db.session() as s:
        await scope_all_orgs(s)
        states = {r.org_id: r.status for r in (await s.execute(text("SELECT * FROM pl_runs")))}
    assert states == {"org-a": "succeeded", "org-b": "cancelled"}


async def test_writing_into_another_organization_is_refused(db):
    async with db.session() as s:
        await scope_org(s, "org-a")
        s.add(Run(org_id="org-b", workflow="x", version=1, input={}))
        with pytest.raises(DBAPIError, match="row-level security"):
            await s.flush()
        await s.rollback()
