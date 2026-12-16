import os

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import create_async_engine
from tsp.db import normalize_url

BASE_URL = os.environ.get(
    "TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test"
)
# A database of its own: other suites drop shared tables and `alembic_version` while they run.
URL = BASE_URL.rsplit("/", 1)[0] + "/tsp_graph_test"
TABLES = (
    "g_enrichments, g_observations, g_series, g_stances, g_links, g_claims, g_documents, "
    "g_aliases, g_entities, alembic_version"
)
ORG = "org-1"
OTHER_ORG = "org-2"


async def _ensure_database() -> None:
    engine = create_async_engine(normalize_url(BASE_URL), isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as c:
            exists = (
                await c.execute(text("SELECT 1 FROM pg_database WHERE datname = 'tsp_graph_test'"))
            ).first()
            if not exists:
                await c.execute(text("CREATE DATABASE tsp_graph_test TEMPLATE template0"))
    finally:
        await engine.dispose()


APP_ROLE = "tsp_graph_app"  # an ordinary role, so row-level security binds


async def grant_app_role(db) -> None:
    """Create the ordinary role the tests run as and let it use the graph tables."""
    async with db.session() as s:
        await s.execute(
            text(
                f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='{APP_ROLE}') "
                f"THEN CREATE ROLE {APP_ROLE} NOLOGIN; END IF; END $$"
            )
        )
        for kind in ("TABLES", "SEQUENCES"):
            await s.execute(text(f"GRANT ALL ON ALL {kind} IN SCHEMA public TO {APP_ROLE}"))


def run_as_app_role(db):
    """Run every transaction on ``db`` as the ordinary role, as production does. The tests connect
    as a superuser, which skips row-level security, so a missing scope would otherwise pass here
    and fail live. Returns the function that switches it off again."""

    def as_app_role(conn) -> None:
        conn.exec_driver_sql(f"SET LOCAL ROLE {APP_ROLE}")

    event.listen(db.engine.sync_engine, "begin", as_app_role)
    return lambda: event.remove(db.engine.sync_engine, "begin", as_app_role)
