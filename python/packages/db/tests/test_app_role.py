"""The app's own database role: provisioned from the owner, ordinary, and bound by row-level security."""

import asyncio
import os
import uuid
from pathlib import Path

import pytest
from sqlalchemy import make_url, text
from sqlalchemy.exc import DBAPIError
from tsp.db import (
    AppRoleError,
    Database,
    all_orgs_scope,
    org_policy_sql,
    org_scope,
    provision_app_role,
    role_of,
    role_problems,
    scope_all_orgs,
    scope_org,
    upgrade,
    url_as,
)

URL = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
FIXTURE = Path(__file__).parent / "migrations_fixture"
TABLES = "tsp_role_notes, tsp_role_later, tsp_test_items, alembic_version"


def as_user(user: str, password: str) -> str:
    return url_as(URL, user, password)


@pytest.fixture
async def owner():
    d = Database(URL)
    try:
        await d.ping()
    except Exception:
        pytest.skip("no Postgres at TSP_TEST_DATABASE_URL")
    role = f"tsp_app_{uuid.uuid4().hex[:8]}"
    async with d.session() as s:
        await s.execute(text(f"DROP TABLE IF EXISTS {TABLES}"))
        await s.execute(text("CREATE TABLE tsp_role_notes (id int primary key, org_id text)"))
        await s.execute(text("INSERT INTO tsp_role_notes VALUES (1, 'a'), (2, 'b')"))
        for sql in org_policy_sql("tsp_role_notes"):
            await s.execute(text(sql))
    yield d, role
    async with d.session() as s:
        await s.execute(text(f"DROP TABLE IF EXISTS {TABLES}"))
        await s.execute(
            text(
                f"DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN "
                f"EXECUTE 'DROP OWNED BY {role}'; EXECUTE 'DROP ROLE {role}'; END IF; END $$"
            )
        )
    await d.dispose()


async def provision(role: str, password: str = "first-pass") -> str:
    app = as_user(role, password)
    assert await asyncio.to_thread(provision_app_role, URL, app) == role
    return app


async def test_the_role_reads_and_writes_rows_but_changes_no_schema(owner):
    _, role = owner
    app = Database(await provision(role))
    try:
        async with app.engine.connect() as conn:
            assert await role_problems(conn) == []
        async with app.session() as s:
            await scope_org(s, "a")
            await s.execute(text("INSERT INTO tsp_role_notes VALUES (3, 'a')"))
            await s.execute(text("UPDATE tsp_role_notes SET org_id = 'a' WHERE id = 3"))
            await s.execute(text("DELETE FROM tsp_role_notes WHERE id = 3"))
        for ddl in (
            "CREATE TABLE tsp_role_later (id int)",
            "ALTER TABLE tsp_role_notes ADD COLUMN x int",
            "TRUNCATE tsp_role_notes",
            "DROP TABLE tsp_role_notes",
        ):
            with pytest.raises(DBAPIError, match="permission denied|must be owner"):
                async with app.session() as s:
                    await s.execute(text(ddl))
    finally:
        await app.dispose()


async def test_row_level_security_binds_the_role_and_not_the_owner(owner):
    db, role = owner
    app = Database(await provision(role))
    try:
        async with app.session() as s:
            assert (await s.execute(text("SELECT count(*) FROM tsp_role_notes"))).scalar() == 0
            await scope_org(s, "a")
            ids = (await s.execute(text("SELECT id FROM tsp_role_notes"))).scalars().all()
            assert ids == [1]
            await scope_all_orgs(s)
            assert (await s.execute(text("SELECT count(*) FROM tsp_role_notes"))).scalar() == 2
        # the owner (a superuser here) skips the policies, which is why the app must not be it
        async with db.engine.connect() as conn:
            assert "is a superuser" in await role_problems(conn)
            assert (await conn.execute(text("SELECT count(*) FROM tsp_role_notes"))).scalar() == 2
    finally:
        await app.dispose()


async def test_scope_blocks_put_back_the_callers_scope(owner):
    _, role = owner
    app = Database(await provision(role))
    ids = text("SELECT id FROM tsp_role_notes ORDER BY id")
    try:
        async with app.session() as s:
            await scope_org(s, "a")
            async with all_orgs_scope(s):
                assert (await s.execute(ids)).scalars().all() == [1, 2]
            assert (await s.execute(ids)).scalars().all() == [1]  # the caller's organization again
            async with org_scope(s, "b"):
                assert (await s.execute(ids)).scalars().all() == [2]
            assert (await s.execute(ids)).scalars().all() == [1]
            await scope_all_orgs(s)
            async with org_scope(s, "b"):
                assert (await s.execute(ids)).scalars().all() == [2]
            assert (await s.execute(ids)).scalars().all() == [1, 2]  # back to every organization
    finally:
        await app.dispose()


async def test_running_again_rotates_the_password_and_keeps_the_grants(owner):
    _, role = owner
    old = await provision(role, "first-pass")
    new = await provision(role, "second-pass")
    stale = Database(old)
    with pytest.raises(Exception, match="password authentication failed"):
        await stale.ping()
    await stale.dispose()
    app = Database(new)
    async with app.session() as s:
        await scope_org(s, "b")
        assert (await s.execute(text("SELECT id FROM tsp_role_notes"))).scalars().all() == [2]
    await app.dispose()


async def test_tables_the_owner_creates_later_are_granted_too(owner):
    db, role = owner
    app = Database(await provision(role))
    async with db.session() as s:
        await s.execute(text("CREATE TABLE tsp_role_later (id int)"))
    async with app.session() as s:
        await s.execute(text("INSERT INTO tsp_role_later VALUES (1)"))
        assert (await s.execute(text("SELECT count(*) FROM tsp_role_later"))).scalar() == 1
    await app.dispose()


async def test_migrating_with_an_app_url_grants_the_new_tables_and_keeps_the_version_read_only(
    owner,
):
    _, role = owner
    app_url = as_user(role, "first-pass")
    await asyncio.to_thread(upgrade, URL, FIXTURE, app_url=app_url)
    app = Database(app_url)
    try:
        async with app.session() as s:
            await s.execute(text("INSERT INTO tsp_test_items VALUES (1, 'a')"))
            assert (
                await s.execute(text("SELECT version_num FROM alembic_version"))
            ).scalar() == "0001"
        with pytest.raises(DBAPIError, match="permission denied"):
            async with app.session() as s:
                await s.execute(text("UPDATE alembic_version SET version_num = 'x'"))
    finally:
        await app.dispose()


async def test_the_cli_provisions_from_an_app_url(owner):
    import sys

    _, role = owner
    p = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "tsp.db.cli", "migrate", "--url", URL,
        "--script-location", str(FIXTURE), "--app-url", as_user(role, "cli-pass"),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )  # fmt: skip
    out, err = await p.communicate()
    assert p.returncode == 0, err.decode()[-500:]
    assert f"app role {role} granted the tables" in out.decode()
    assert "cli-pass" not in out.decode() + err.decode()


async def test_refuses_the_owner_itself_and_odd_names(owner):
    _, role = owner
    owner_user, owner_password = role_of(URL)
    with pytest.raises(AppRoleError, match="same role"):
        await asyncio.to_thread(provision_app_role, URL, URL)
    for bad in ("Robert", "x; DROP TABLE y", "a-b"):
        with pytest.raises(AppRoleError, match="lower case"):
            await asyncio.to_thread(provision_app_role, URL, as_user(bad, "p"))
    no_password = make_url(URL)._replace(username=role, password=None)
    with pytest.raises(AppRoleError, match="password"):
        await asyncio.to_thread(
            provision_app_role, URL, no_password.render_as_string(hide_password=False)
        )
    assert owner_user and owner_password


async def test_refuses_a_role_that_would_bypass_the_policies(owner):
    db, role = owner
    async with db.session() as s:
        await s.execute(text(f"CREATE ROLE {role} LOGIN BYPASSRLS"))
    with pytest.raises(AppRoleError, match="BYPASSRLS"):
        await asyncio.to_thread(provision_app_role, URL, as_user(role, "p"))
