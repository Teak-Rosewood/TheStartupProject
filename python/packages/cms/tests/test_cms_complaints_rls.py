"""Row-level security on the complaints desk (migration cms_0004). The whole CMS suite runs as an
ordinary role (see conftest), so every other complaints test also proves the desk scopes itself;
these tests check the isolation itself."""

from datetime import timedelta

from sqlalchemy import text
from tsp.audit import Actor
from tsp.cms import ComplaintsConfig, ComplaintsDesk
from tsp.db import scope_all_orgs, scope_org


async def count(session, table: str) -> int:
    return (await session.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()


async def test_complaints_are_visible_only_to_their_organization(db, clock):
    async with db.session() as s:
        desk = ComplaintsDesk(s, config=ComplaintsConfig(), clock=clock)
        for org in ("org-a", "org-b"):
            await desk.intake(org, "Reader", "r@example.com", "other", "Something is wrong here.")

    async with db.session() as s:
        assert await count(s, "cms_complaints") == 0  # no scope set: nothing
        await scope_org(s, "org-a")
        assert await count(s, "cms_complaints") == 1
        assert await count(s, "cms_complaint_events") >= 1
        await scope_all_orgs(s)
        assert await count(s, "cms_complaints") == 2

    async with db.session() as s:
        desk = ComplaintsDesk(s, config=ComplaintsConfig(), clock=clock)
        rows = await desk.listing("org-b")
        assert [c.org_id for c in rows] == ["org-b"]
        # Even a query that forgets its org filter sees only the scoped organization.
        assert await count(s, "cms_complaints") == 1


async def test_the_desk_works_end_to_end_when_the_policy_binds(db, clock):
    """Intake, staff actions, the deadline sweep and the report, one organization apart from the
    other."""
    async with db.session() as s:
        desk = ComplaintsDesk(s, config=ComplaintsConfig(), clock=clock)
        staff = Actor("bo", "reviewer")
        a = await desk.intake(
            "org-a", "Reader", "r@example.com", "other", "Something is wrong here."
        )
        b = await desk.intake(
            "org-b", "Reader", "r@example.com", "other", "Something else is wrong."
        )
        await desk.acknowledge("org-a", a.id, staff)
        await desk.note("org-a", a.id, staff, "looking into it")
        assert "received" in {e.kind for e in await desk.events("org-a", a.id)}
        try:
            await desk.get("org-a", b.id)
            raise AssertionError("org-a must not reach org-b's complaint")
        except LookupError:
            pass
        clock.at += timedelta(days=60)
        swept = await desk.run_sla()
        assert set(swept["escalated"]) | set(swept["warned"]) >= {b.id}
        month = a.received_at.strftime("%Y-%m")
        assert (await desk.report("org-a", month))["total"] == 1
