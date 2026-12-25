import asyncio
import os
from pathlib import Path

import pytest
from sqlalchemy import text
from tsp.db import Database, upgrade, url_as

URL = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
# An ordinary role that owns nothing, provisioned by ``upgrade`` as in production, so a missing
# grant or a statement only the owner may run fails here instead of live. URL sets up and tears down.
APP_URL = url_as(URL, "tsp_suite_app", "suite-test")
LEGAL_SRC = Path(__file__).parents[4] / "docs" / "legal"


async def _drop(d: Database) -> None:
    async with d.session() as s:
        await s.execute(
            text(
                "DROP TABLE IF EXISTS retention_policies, consents, data_requests, evidence, audit_log, alembic_version CASCADE"
            )
        )
        await s.execute(text("DROP FUNCTION IF EXISTS tsp_audit_log_immutable() CASCADE"))


@pytest.fixture
async def db(tmp_path):
    d = Database(URL)
    try:
        await d.ping()
    except Exception:
        pytest.skip("no Postgres at TSP_TEST_DATABASE_URL")
    await _drop(d)
    app = tmp_path / "migrations"
    (app / "versions").mkdir(parents=True)
    (app / "env.py").write_text("from tsp.db import run_alembic_env\nrun_alembic_env(None)\n")
    (app / "script.py.mako").write_text("")
    await asyncio.to_thread(
        upgrade, URL, app, modules=["tsp.audit", "tsp.compliance"], app_url=APP_URL
    )
    app_db = Database(APP_URL)
    yield app_db
    await app_db.dispose()
    async with d.session() as s:
        await s.execute(text("ALTER TABLE audit_log DISABLE TRIGGER USER"))
    await _drop(d)
    await d.dispose()


@pytest.fixture
async def owner(db):
    """The schema owner, for what the app role may not do."""
    d = Database(URL)
    yield d
    await d.dispose()
