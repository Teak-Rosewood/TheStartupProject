import asyncio
import os
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from tsp.audit import Actor, AuditLog
from tsp.db import Database, upgrade, url_as
from tsp.jobs import (
    Job,
    build_admin_router,
    dead_summary,
    enqueue,
    list_dead,
    purge_dead,
    retry_dead,
)
from tsp.server import Settings, create_app, db_session

URL = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
APP_URL = url_as(URL, "tsp_suite_app", "suite-test")
STAFF = Actor("staff-1", "staff")
DROP = "DROP TABLE IF EXISTS jobs, cron_jobs, audit_log, alembic_version CASCADE"


@pytest.fixture
async def db(tmp_path):
    d = Database(URL)
    try:
        await d.ping()
    except Exception:
        pytest.skip("no Postgres at TSP_TEST_DATABASE_URL")
    async with d.session() as s:
        await s.execute(text("ALTER TABLE IF EXISTS audit_log DISABLE TRIGGER USER"))
        await s.execute(text(DROP))
        await s.execute(text("DROP FUNCTION IF EXISTS tsp_audit_log_immutable() CASCADE"))
    app = tmp_path / "migrations"
    (app / "versions").mkdir(parents=True)
    (app / "env.py").write_text("from tsp.db import run_alembic_env\nrun_alembic_env(None)\n")
    (app / "script.py.mako").write_text("")
    await asyncio.to_thread(upgrade, URL, app, modules=["tsp.audit", "tsp.jobs"], app_url=APP_URL)
    app_db = Database(APP_URL)
    yield app_db
    await app_db.dispose()
    async with d.session() as s:
        await s.execute(text("ALTER TABLE audit_log DISABLE TRIGGER USER"))
        await s.execute(text(DROP))
    await d.dispose()


async def seed(db):
    """Three dead jobs (two 'email', one 'report' on another queue), one queued, one done."""
    async with db.session() as s:
        for i, (name, queue) in enumerate(
            (("email", "default"), ("email", "default"), ("report", "slow"))
        ):
            await enqueue(s, name, {"n": name}, queue=queue, unique_key=f"k{i}")
        await enqueue(s, "email", {})
        await s.flush()
        await s.execute(
            text(
                "UPDATE jobs SET status='dead', attempts=5, last_error='boom', "
                "finished_at = now() - interval '10 days' WHERE id IN (1, 2, 3)"
            )
        )
        await s.execute(text("UPDATE jobs SET finished_at = now() WHERE id = 3"))


async def test_listing_and_summary(db):
    await seed(db)
    async with db.session() as s:
        rows = await list_dead(s)
        assert [r.id for r in rows] == [3, 2, 1] and rows[0].last_error == "boom"
        assert [r.id for r in await list_dead(s, name="email")] == [2, 1]
        assert [r.id for r in await list_dead(s, queue="slow")] == [3]
        assert [r.id for r in await list_dead(s, before_id=2, limit=5)] == [1]
        summ = await dead_summary(s)
        assert [(x["name"], x["queue"], x["count"]) for x in summ] == [
            ("email", "default", 2),
            ("report", "slow", 1),
        ]


async def test_retry_requeues_with_fresh_attempts_and_is_audited(db):
    await seed(db)
    async with db.session() as s:
        with pytest.raises(ValueError, match="which jobs"):
            await retry_dead(s, actor=STAFF)
        assert await retry_dead(s, actor=STAFF, ids=[1, 4]) == 1  # 4 is queued, not dead
        assert await retry_dead(s, actor=STAFF, name="email") == 1  # only the remaining dead one
        assert await retry_dead(s, actor=STAFF, name="nothing") == 0
    async with db.session() as s:
        j = (await s.execute(select(Job).where(Job.id == 1))).scalar_one()
        assert (j.status, j.attempts, j.finished_at, j.locked_by) == ("queued", 0, None, None)
        assert [r.id for r in await list_dead(s)] == [3]
        audit = (await s.execute(select(AuditLog.action, AuditLog.meta))).all()
        assert [a for a, _ in audit] == ["jobs.dead_retried"] * 2
        assert audit[0][1]["count"] == 1 and audit[0][1]["ids"] == [1]


async def test_purge_only_removes_old_dead_jobs_and_frees_their_keys(db):
    await seed(db)
    async with db.session() as s:
        with pytest.raises(ValueError):
            await purge_dead(s, actor=STAFF, older_than=timedelta(days=-1))
        assert await purge_dead(s, actor=STAFF, older_than=timedelta(days=7), queue="slow") == 0
        assert await purge_dead(s, actor=STAFF, older_than=timedelta(days=7)) == 2
        assert await purge_dead(s, actor=STAFF, older_than=timedelta(days=7)) == 0
    async with db.session() as s:
        left = (await s.execute(select(Job.id, Job.status).order_by(Job.id))).all()
        assert left == [(3, "dead"), (4, "queued")]  # the fresh dead job and the queued one stay
        assert (await s.execute(select(AuditLog.action))).scalars().all() == ["jobs.dead_purged"]


async def test_http_endpoints(db):
    await seed(db)

    async def staff():
        return SimpleNamespace(sub="staff-1")

    app = create_app(Settings(database_url=APP_URL))
    app.include_router(build_admin_router(staff, db_session), prefix="/api")
    with TestClient(app) as c:
        assert [j["id"] for j in c.get("/api/jobs/dead", params={"name": "email"}).json()] == [2, 1]
        assert c.get("/api/jobs/dead/summary").json()[0]["count"] == 2
        assert c.post("/api/jobs/dead/retry", json={}).status_code == 422
        assert c.post("/api/jobs/dead/retry", json={"ids": [1]}).json() == {"retried": 1}
        assert c.delete("/api/jobs/dead", params={"older_than_days": 7}).json() == {"purged": 1}
        assert c.delete("/api/jobs/dead").status_code == 422  # the age is required
