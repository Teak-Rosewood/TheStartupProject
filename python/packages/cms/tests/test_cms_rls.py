"""Row-level security on the rest of the CMS (migration cms_0005). The whole CMS suite runs as an
ordinary role (see conftest), so every other test also proves the services scope themselves; these
tests check the isolation itself."""

from datetime import timedelta

import pytest
from cms_support import APP_ROLE
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from tsp.audit import Actor
from tsp.cms import CmsService, Item, TranslationMemory, Windows


from tsp.cms import CmsService, Item, LinkCheck, Windows


from tsp.cms import CmsService, Item, RelatedPin, Windows
from tsp.db import scope_all_orgs, scope_org

ANN, BO = Actor("ann", "editor"), Actor("bo", "reviewer")
BODY = [{"type": "paragraph", "text": "Whisk the eggs."}]
OWN_ORG = (
    "cms_items",
    "cms_corrections",
    "cms_disclosure_templates",
    "cms_windows",
    "cms_series",
    "cms_tm",
)
OF_ITEM = ("cms_versions", "cms_variants", "cms_reviews", "cms_check_results", "cms_series_items")


    "cms_link_checks",


    "cms_related_pins",
)
OF_ITEM = ("cms_versions", "cms_variants", "cms_reviews", "cms_check_results")


async def count(s, table: str) -> int:
    return (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()


async def ready(svc: CmsService, org: str, slug: str, *, title: str = "Pancakes") -> Item:
    item = await svc.create(org, "recipe", slug, "ann")
    await svc.save_version(org, item.id, "en", title=title, body=BODY, created_by="ann")
    await svc.submit(org, item.id, ANN)
    await svc.approve(org, item.id, BO)
    return item


async def activity(db, clock) -> dict[str, Item]:
    """Each of two organizations publishes an item, logs a note, decides a review, sets its
    disclosure wording and opens a window, so every CMS table has rows of both."""
    items = {}
    for org in ("org-a", "org-b"):
        async with db.session() as s:
            svc = CmsService(s, clock=clock)
            item = await ready(svc, org, "pancakes")
            await svc.publish(org, item.id, BO)
            await svc.add_note(org, item.id, "clarification", "Eggs are optional.", BO)
            await svc.decide_review(org, item.id, "living", BO)
            await svc.set_disclosure_template(org, "ai_assistance", "en", f"{org} uses AI.")
            await Windows(s, clock=clock).create(
                org, "election", clock.at, clock.at + timedelta(days=1)
            )
            series = await svc.create_series(org, "explainer", "Explainer", BO)
            await svc.set_series_items(org, series.id, [item.id], BO)

            await TranslationMemory(s, org).store("Hello.", "Namaste.", "en", "hi")


            await scope_org(s, org)
            s.add(
                LinkCheck(
                    org_id=org, item_id=item.id, url="https://x.example/", kind="external",
                    state="ok", status=200, checked_at=clock.at,
                )
            )  # fmt: skip


            other = await svc.create(org, "recipe", "pinned-story", "ann")
            await scope_org(s, org)
            s.add(RelatedPin(org_id=org, item_id=item.id, related_id=other.id, position=0))
            items[org] = item
    return items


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


async def test_every_cms_table_has_a_forced_policy(db):
    async with db.session() as s:
        rows = (
            await s.execute(
                text(
                    "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                    "WHERE relkind = 'r' AND relname LIKE 'cms\\_%'"
                )
            )
        ).all()
    complaints = {"cms_complaints", "cms_complaint_events"}
    assert {r[0] for r in rows} == {*OWN_ORG, *OF_ITEM, *complaints}  # a new table needs one too
    assert all(r[1] and r[2] for r in rows)


async def test_each_organization_sees_only_its_own_rows(db, clock):
    await activity(db, clock)
    async with db.session() as s:
        for table in (*OWN_ORG, *OF_ITEM):
            assert await count(s, table) == 0, table  # no scope: nothing
        await scope_all_orgs(s)
        everything = {t: await count(s, t) for t in OF_ITEM}
        assert all(n >= 2 for n in everything.values()), everything
        await scope_org(s, "org-a")
        for table in OWN_ORG:
            orgs = (await s.execute(text(f"SELECT DISTINCT org_id FROM {table}"))).scalars().all()
            assert orgs == ["org-a"], table  # a query that forgets its org filter
        for table in OF_ITEM:  # children follow their item (check results, their version)
            assert await count(s, table) == everything[table] // 2, table


async def test_writing_into_another_organization_is_refused(db, clock):
    items = await activity(db, clock)
    async with db.session() as s:
        await scope_org(s, "org-a")
        s.add(Item(org_id="org-b", type="recipe", slug="sneaky"))
        with pytest.raises(DBAPIError, match="row-level security"):
            await s.flush()
        await s.rollback()
    async with db.session() as s:
        await scope_org(s, "org-a")
        n = await s.execute(
            text("UPDATE cms_items SET slug = 'taken' WHERE id = :i"), {"i": items["org-b"].id}
        )
        assert n.rowcount == 0  # another organization's rows are not there to change


async def test_an_organization_cannot_reach_another_ones_items(db, clock):
    items = await activity(db, clock)
    async with db.session() as s:
        svc = CmsService(s, clock=clock)
        b = items["org-b"]
        with pytest.raises(LookupError):
            await svc.get("org-a", b.id)
        with pytest.raises(LookupError):
            await svc.diff("org-a", b.current_version_id, b.current_version_id)
        assert [c["slug"] for c in await svc.corrections("org-a")] == ["pancakes"]
        assert (await svc.disclosure("org-b", "ai_assistance", "en"))["text"] == "org-b uses AI."
        assert [w.org_id for w in await Windows(s, clock=clock).active("org-b")] == ["org-b"]


async def test_the_publish_sweep_covers_every_organization(db, clock):
    """Due items of two organizations, the second one blocked by its checks: the sweep publishes
    the first, and puts the second back to approved after the first moved the scope."""
    at = clock.at + timedelta(hours=1)
    async with db.session() as s:
        svc = CmsService(s, clock=clock)
        ok = await ready(svc, "org-a", "ok")
        bad = await ready(svc, "org-b", "bad", title="")
        await svc.schedule("org-a", ok.id, at, BO)
        await svc.schedule("org-b", bad.id, at + timedelta(minutes=1), BO)
    clock.at = at + timedelta(minutes=5)
    async with db.session() as s:
        assert await CmsService(s, clock=clock).publish_due() == [ok.id]
    async with db.session() as s:
        await scope_all_orgs(s)
        states = dict((await s.execute(text("SELECT slug, state FROM cms_items"))).all())
    assert states == {"ok": "published", "bad": "approved"}


async def test_the_lifecycle_sweep_covers_every_organization(db, clock):
    async with db.session() as s:
        svc = CmsService(s, clock=clock)
        ids = []
        for org in ("org-a", "org-b"):
            item = await ready(svc, org, "pancakes")
            ids.append((await svc.publish(org, item.id, BO)).id)
    clock.at += timedelta(days=400)
    async with db.session() as s:
        got = await CmsService(s, clock=clock).run_lifecycle()
    assert sorted(got["frozen"]) == sorted(ids)


async def test_the_items_list_holds_only_the_organizations_own_items(db, clock):
    items = await activity(db, clock)
    async with db.session() as s:
        svc = CmsService(s, clock=clock)
        await svc.create("org-b", "recipe", "waffles", "zed")
        rows, total = await svc.list_items("org-a")
        # the activity's story and the one a related pin points at
        assert total == 2 and {i.org_id for i, _ in rows} == {"org-a"}
        assert items["org-a"].id in {i.id for i, _ in rows}
        rows, total = await svc.list_items("org-b")
        assert total == 3 and {i.org_id for i, _ in rows} == {"org-b"}
        # a version id of another organization's item does not open from yours
        with pytest.raises(LookupError):
            await svc.version("org-a", items["org-a"].id, items["org-b"].current_version_id)
