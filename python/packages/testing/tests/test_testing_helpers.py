import os

import pytest
from sqlalchemy import text
from tsp.accounts import Accounts
from tsp.db import Database, scope_org
from tsp.testing import (
    app_role,
    make_org,
    make_story,
    make_user,
    migrated_database,
    scratch_database,
)

BASE = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")


async def test_builders_make_rows_and_the_app_role_makes_row_security_bind():
    try:
        url = await migrated_database(
            BASE,
            "tsp_testing_helpers",
            ["tsp.audit", "tsp.jobs", "tsp.flags", "tsp.accounts", "tsp.cms"],
        )
    except Exception:
        pytest.skip("no Postgres at TSP_TEST_DATABASE_URL")
    db = Database(url)
    stop = await app_role(db, "tsp_testing_helpers_app")
    try:
        async with db.session() as s:
            user = await make_user(s, "alice")
            assert user.email == "alice@example.com"
            org_a = await make_org(s, "alice", "Acme")
            org_b = await make_org(s, "bob", "Beta")
            await scope_org(s, org_a.id)
            await make_story(s, org_a.id, "hello", title="Hello")
            await scope_org(s, org_b.id)
            await make_story(s, org_b.id, "other")
        async with db.session() as s:
            await scope_org(s, org_a.id)
            slugs = (await s.execute(text("SELECT slug FROM cms_items"))).scalars().all()
            assert slugs == ["hello"]  # row-level security hides org_b's story from org_a
            assert (
                await s.execute(text("SELECT current_user"))
            ).scalar_one() == "tsp_testing_helpers_app"
    finally:
        stop()
        await db.dispose()


async def test_names_are_checked_before_they_reach_sql():
    with pytest.raises(ValueError):
        await scratch_database(BASE, "bad name; drop")
    assert isinstance(Accounts(), Accounts)
