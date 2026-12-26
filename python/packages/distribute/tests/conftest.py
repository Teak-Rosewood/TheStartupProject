import asyncio

import pytest
from distribute_support import URL
from sqlalchemy import text
from tsp.db import Database, upgrade, url_as

# An ordinary role that owns nothing, provisioned by ``upgrade`` as in production, so a missing
# grant or a statement only the owner may run fails here instead of live. URL sets up and tears down.
APP_URL = url_as(URL, "tsp_suite_app", "suite-test")
TABLES = "webhook_deliveries, webhook_endpoints, emails, email_suppressions, email_preferences, notification_preferences, notification_settings, held_pushes, device_tokens, notifications, jobs, cron_jobs, alembic_version"


@pytest.fixture
async def db(tmp_path):
    d = Database(URL, pool_size=10)
    try:
        await d.ping()
    except Exception:
        pytest.skip("no Postgres at TSP_TEST_DATABASE_URL")
    async with d.session() as s:
        await s.execute(text(f"DROP TABLE IF EXISTS {TABLES} CASCADE"))
    app = tmp_path / "migrations"
    (app / "versions").mkdir(parents=True)
    (app / "env.py").write_text("from tsp.db import run_alembic_env\nrun_alembic_env(None)\n")
    (app / "script.py.mako").write_text("")
    modules = ["tsp.jobs", "tsp.notify"]
    await asyncio.to_thread(upgrade, URL, app, modules=modules, app_url=APP_URL)
    app_db = Database(APP_URL, pool_size=10)
    yield app_db
    await app_db.dispose()
    async with d.session() as s:
        await s.execute(text(f"DROP TABLE IF EXISTS {TABLES} CASCADE"))
    await d.dispose()
