import asyncio
import os

import pytest
from sqlalchemy import text
from tsp.db import Database, upgrade, url_as

URL = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
# An ordinary role that owns nothing, provisioned by ``upgrade`` as in production, so a missing
# grant or a statement only the owner may run fails here instead of live. URL sets up and tears down.
APP_URL = url_as(URL, "tsp_suite_app", "suite-test")


async def _drop(d):
    async with d.session() as s:
        await s.execute(text("DROP TABLE IF EXISTS jobs, cron_jobs, alembic_version CASCADE"))


@pytest.fixture
async def db(tmp_path):
    d = Database(URL, pool_size=10)
    try:
        await d.ping()
    except Exception:
        pytest.skip("no Postgres at TSP_TEST_DATABASE_URL")
    await _drop(d)
    app = tmp_path / "migrations"
    (app / "versions").mkdir(parents=True)
    (app / "env.py").write_text("from tsp.db import run_alembic_env\nrun_alembic_env(None)\n")
    (app / "script.py.mako").write_text("")
    await asyncio.to_thread(upgrade, URL, app, modules=["tsp.jobs"], app_url=APP_URL)
    app_db = Database(APP_URL, pool_size=10)
    yield app_db
    await app_db.dispose()
    await _drop(d)
    await d.dispose()


@pytest.fixture
async def owner(db):
    """The schema owner, for what the app role may not do."""
    d = Database(URL)
    yield d
    await d.dispose()
