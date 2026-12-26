import asyncio
import os
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from tsp.audit import Actor, client_ip, migrations_path, record
from tsp.db import Database, upgrade, url_as

URL = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
# An ordinary role that owns nothing, provisioned by ``upgrade`` as in production, so a missing
# grant or a statement only the owner may run fails here instead of live. URL sets up and tears down.
APP_URL = url_as(URL, "tsp_suite_app", "suite-test")
APP_MIGRATIONS = None  # the audit branch alone needs no app migrations


@pytest.fixture
async def db(tmp_path):
    d = Database(URL)
    try:
        await d.ping()
    except Exception:
        pytest.skip("no Postgres at TSP_TEST_DATABASE_URL")
    async with d.session() as s:
        await s.execute(text("DROP TABLE IF EXISTS audit_log, alembic_version CASCADE"))
        await s.execute(text("DROP FUNCTION IF EXISTS tsp_audit_log_immutable() CASCADE"))
    # an app migrations folder with no versions: only the module's branch applies
    (tmp_path / "versions").mkdir()
    (tmp_path / "env.py").write_text("from tsp.db import run_alembic_env\nrun_alembic_env(None)\n")
    (tmp_path / "script.py.mako").write_text("")
    await asyncio.to_thread(upgrade, URL, tmp_path, modules=["tsp.audit"], app_url=APP_URL)
    app_db = Database(APP_URL)
    yield app_db
    await app_db.dispose()
    async with d.session() as s:
        await s.execute(text("ALTER TABLE audit_log DISABLE TRIGGER USER"))
        await s.execute(text("DROP TABLE IF EXISTS audit_log, alembic_version CASCADE"))
        await s.execute(text("DROP FUNCTION IF EXISTS tsp_audit_log_immutable() CASCADE"))
    await d.dispose()


@pytest.fixture
async def owner(db):
    """The schema owner, for what the app role may not do."""
    d = Database(URL)
    yield d
    await d.dispose()


def req(xff=None, host="10.0.0.9", request_id="rid-1"):
    return SimpleNamespace(
        headers={"x-forwarded-for": xff} if xff else {},
        client=SimpleNamespace(host=host),
        state=SimpleNamespace(request_id=request_id),
    )


def test_migrations_path_exists():
    assert migrations_path().is_dir() and list(migrations_path().glob("audit_*.py"))


def test_client_ip_trusts_only_the_entry_the_edge_added():
    # The client sent "198.51.100.66"; CloudFront appended the real viewer, 203.0.113.5.
    assert client_ip(req("198.51.100.66, 203.0.113.5")) == "203.0.113.5"
    assert client_ip(req("203.0.113.5")) == "203.0.113.5"
    assert client_ip(req()) == "10.0.0.9"
    # Two proxies (CloudFront, then a load balancer): the viewer is second from the right.
    assert client_ip(req("198.51.100.66, 203.0.113.5, 130.176.0.1"), hops=2) == "203.0.113.5"
    assert client_ip(req("203.0.113.5"), hops=2) == "203.0.113.5"
    # Nothing in front: the header is ignored.
    assert client_ip(req("198.51.100.66"), hops=0) == "10.0.0.9"


def test_client_ip_hops_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("TSP_TRUSTED_PROXY_HOPS", "0")
    assert client_ip(req("198.51.100.66")) == "10.0.0.9"
    monkeypatch.setenv("TSP_TRUSTED_PROXY_HOPS", "2")
    assert client_ip(req("198.51.100.66, 203.0.113.5, 130.176.0.1")) == "203.0.113.5"


async def test_record_stores_all_fields(db):
    async with db.session() as s:
        await record(
            s,
            "user.disabled",
            actor=Actor("admin-1", "support"),
            target=("user", "u-9"),
            request=req("198.51.100.7"),
            reason="abuse",
        )
    async with db.session() as s:
        row = (
            await s.execute(
                text(
                    "select actor_sub, actor_role, action, target_type, target_id, ip, request_id, meta from audit_log"
                )
            )
        ).one()
    assert tuple(row)[:7] == (
        "admin-1",
        "support",
        "user.disabled",
        "user",
        "u-9",
        "198.51.100.7",
        "rid-1",
    )
    assert row.meta == {"reason": "abuse"}


async def test_rows_cannot_be_changed_or_removed(db, owner):
    async with db.session() as s:
        await record(s, "x", actor=Actor(None, "system"))
    changes = ("UPDATE audit_log SET action = 'y'", "DELETE FROM audit_log")
    # The trigger stops the app and the owner alike; the app may not truncate at all.
    for who, statements, why in (
        (db, changes, "append-only"),
        (db, ("TRUNCATE audit_log",), "permission denied"),
        (owner, (*changes, "TRUNCATE audit_log"), "append-only"),
    ):
        for stmt in statements:
            with pytest.raises(DBAPIError, match=why):
                async with who.session() as s:
                    await s.execute(text(stmt))
    async with db.session() as s:
        assert (await s.execute(text("select count(*) from audit_log"))).scalar_one() == 1


async def test_record_rolls_back_with_the_caller(db):
    with pytest.raises(RuntimeError):
        async with db.session() as s:
            await record(s, "x", actor=Actor("a"))
            raise RuntimeError("boom")
    async with db.session() as s:
        assert (await s.execute(text("select count(*) from audit_log"))).scalar_one() == 0


async def _entries(db, n=3):
    async with db.session() as s:
        for i in range(n):
            await record(s, f"thing.{i}", actor=Actor("u", "user"), target=("t", str(i)), n=i)


async def _age(owner):
    """Back-date the rows so the grace period has passed (owner only: the trigger is switched off)."""
    async with owner.session() as s:
        await s.execute(text("ALTER TABLE audit_log DISABLE TRIGGER USER"))
        await s.execute(
            text(
                "UPDATE audit_log SET ts = ts - interval '1 hour' WHERE action <> 'audit.seal' AND ts > now() - interval '10 minutes'"
            )
        )
        await s.execute(text("ALTER TABLE audit_log ENABLE TRIGGER USER"))


async def test_seals_chain_and_verify(db, owner):
    from tsp.audit import seal, verify

    await _entries(db)
    async with db.session() as s:
        assert await seal(s) is None  # too young to seal
    await _age(owner)
    async with db.session() as s:
        first = await seal(s)
        assert first and first.rows == 3
        assert await seal(s) is None  # nothing new (the seal row itself is not hashed)
    await _entries(db, 2)
    await _age(owner)
    async with db.session() as s:
        second = await seal(s)
        assert second and second.prev_hash == first.hash and second.rows == 2
    async with db.session() as s:
        v = await verify(s, expect_last_hash=second.hash)
    assert v.ok and (v.seals, v.rows, v.last_hash) == (2, 5, second.hash)


async def _tamper(owner, sql):
    async with owner.session() as s:
        await s.execute(text("ALTER TABLE audit_log DISABLE TRIGGER USER"))
        for statement in sql.split("; "):
            await s.execute(text(statement))
        await s.execute(text("ALTER TABLE audit_log ENABLE TRIGGER USER"))


@pytest.mark.parametrize(
    ("sql", "fragment"),
    [
        ("UPDATE audit_log SET actor_sub = 'mallory' WHERE action = 'thing.1'", "no longer match"),
        ("DELETE FROM audit_log WHERE action = 'thing.2'", "rows now"),
        (
            "DELETE FROM audit_log WHERE action = 'thing.1'; "
            "INSERT INTO audit_log (id, action, ts) SELECT 2, 'planted', now()",
            "no longer match",
        ),
    ],
)
async def test_verify_reports_tampering(db, owner, sql, fragment):
    from tsp.audit import seal, verify

    await _entries(db)
    await _age(owner)
    async with db.session() as s:
        await seal(s)
    async with db.session() as s:
        assert (await verify(s)).ok
    await _tamper(owner, sql)
    async with db.session() as s:
        v = await verify(s)
    assert not v.ok and any(fragment in p for p in v.problems)


async def test_removing_a_seal_or_replacing_the_chain_is_caught(db, owner):
    from tsp.audit import seal, verify

    await _entries(db)
    await _age(owner)
    async with db.session() as s:
        one = await seal(s)
    await _entries(db, 1)
    await _age(owner)
    async with db.session() as s:
        two = await seal(s)
    assert one and two
    async with db.session() as s:
        assert not (await verify(s, expect_last_hash=one.hash)).ok  # not the copy you kept
    await _tamper(
        owner,
        f"DELETE FROM audit_log WHERE action = 'audit.seal' AND meta->>'hash' = '{one.hash}'",
    )
    async with db.session() as s:
        v = await verify(s)
    assert not v.ok and any("does not follow" in p for p in v.problems)
