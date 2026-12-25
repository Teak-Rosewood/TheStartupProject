import asyncio
import os

import pytest
from sqlalchemy import event, text
from tsp.db import Database, upgrade

URL = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
APP_ROLE = "tsp_metering_app"  # an ordinary role, so row-level security binds


@pytest.fixture
async def db(tmp_path):
    d = Database(URL)
    try:
        await d.ping()
    except Exception:
        pytest.skip("no Postgres at TSP_TEST_DATABASE_URL")
    async with d.session() as s:
        await s.execute(
            text("DROP TABLE IF EXISTS usage_records, usage_budgets, alembic_version CASCADE")
        )
    app = tmp_path / "migrations"
    (app / "versions").mkdir(parents=True)
    (app / "env.py").write_text("from tsp.db import run_alembic_env\nrun_alembic_env(None)\n")
    (app / "script.py.mako").write_text("")
    await asyncio.to_thread(upgrade, URL, app, modules=["tsp.metering"])
    # Run every test as an ordinary role, as production should: superusers (which the tests connect
    # as) skip row-level security, so a missing scope call would otherwise pass here and fail live.
    async with d.session() as s:
        await s.execute(
            text(
                f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='{APP_ROLE}') "
                f"THEN CREATE ROLE {APP_ROLE} NOLOGIN; END IF; END $$"
            )
        )
        for kind in ("TABLES", "SEQUENCES"):
            await s.execute(text(f"GRANT ALL ON ALL {kind} IN SCHEMA public TO {APP_ROLE}"))

    def as_app_role(conn):
        conn.exec_driver_sql(f"SET LOCAL ROLE {APP_ROLE}")

    event.listen(d.engine.sync_engine, "begin", as_app_role)
    yield d
    event.remove(d.engine.sync_engine, "begin", as_app_role)
    async with d.session() as s:
        await s.execute(
            text("DROP TABLE IF EXISTS usage_records, usage_budgets, alembic_version CASCADE")
        )
    await d.dispose()
