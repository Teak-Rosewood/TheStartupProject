import asyncio

import pytest
from graph_support import TABLES, URL, _ensure_database, grant_app_role, run_as_app_role
from sqlalchemy import text
from tsp.db import Database, upgrade


@pytest.fixture
async def db(tmp_path):
    try:
        await _ensure_database()
    except Exception:
        pytest.skip("no Postgres at TSP_TEST_DATABASE_URL")
    db = Database(URL)
    async with db.session() as s:
        await s.execute(text(f"DROP TABLE IF EXISTS {TABLES} CASCADE"))
    app = tmp_path / "migrations"
    (app / "versions").mkdir(parents=True)
    (app / "env.py").write_text("from tsp.db import run_alembic_env\nrun_alembic_env(None)\n")
    (app / "script.py.mako").write_text("")
    await asyncio.to_thread(upgrade, URL, app, modules=["tsp.graph"])
    await grant_app_role(db)
    stop = run_as_app_role(db)
    yield db
    stop()
    async with db.session() as s:
        await s.execute(text(f"DROP TABLE IF EXISTS {TABLES} CASCADE"))
    await db.dispose()


@pytest.fixture
async def session(db):
    async with db.session() as s:
        yield s
