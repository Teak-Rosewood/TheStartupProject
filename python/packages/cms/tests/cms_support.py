import os
from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import create_async_engine
from tsp.db import normalize_url

BASE_URL = os.environ.get(
    "TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test"
)
# A database of its own: other suites drop shared tables while they run.
URL = BASE_URL.rsplit("/", 1)[0] + "/tsp_cms_test"
TABLES = (
    "cms_complaint_events, cms_complaints, cms_windows, cms_corrections, cms_reviews, cms_disclosure_templates, cms_check_results, cms_variants, cms_series_items, cms_series, cms_items, cms_versions, "
    "cms_complaint_events, cms_complaints, cms_windows, cms_corrections, cms_reviews, cms_disclosure_templates, cms_check_results, cms_tm, cms_variants, cms_items, cms_versions, "


    "cms_link_checks, cms_complaint_events, cms_complaints, cms_windows, cms_corrections, cms_reviews, cms_disclosure_templates, cms_check_results, cms_variants, cms_items, cms_versions, "


    "cms_related_pins, cms_complaint_events, cms_complaints, cms_windows, cms_corrections, cms_reviews, cms_disclosure_templates, cms_check_results, cms_variants, cms_items, cms_versions, "
    "flags, jobs, cron_jobs, audit_log, alembic_version"
    "cms_complaint_events, cms_complaints, cms_windows, cms_corrections, cms_reviews, cms_disclosure_templates, cms_check_results, cms_variants, cms_items, cms_versions, "
    "flags, flag_exposures, flag_schedules, jobs, cron_jobs, audit_log, alembic_version"
)
ORG, OTHER = "org-1", "org-2"
APP_ROLE = "tsp_cms_app"  # an ordinary role, so row-level security binds


class Clock:
    """A settable clock for deadlines and schedules."""

    def __init__(self, at=datetime(2026, 3, 1, 9, 0, tzinfo=UTC)):
        self.at = at

    def __call__(self):
        return self.at


async def ensure_database() -> None:
    engine = create_async_engine(normalize_url(BASE_URL), isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as c:
            if not (
                await c.execute(text("SELECT 1 FROM pg_database WHERE datname = 'tsp_cms_test'"))
            ).first():
                await c.execute(text("CREATE DATABASE tsp_cms_test TEMPLATE template0"))
    finally:
        await engine.dispose()


async def drop_all(db) -> None:
    async with db.session() as s:
        await s.execute(text("ALTER TABLE IF EXISTS audit_log DISABLE TRIGGER USER"))
        await s.execute(
            text("ALTER TABLE IF EXISTS cms_items DROP CONSTRAINT IF EXISTS fk_cms_items_current")
        )
        await s.execute(
            text("ALTER TABLE IF EXISTS cms_items DROP CONSTRAINT IF EXISTS fk_cms_items_published")
        )
        await s.execute(text(f"DROP TABLE IF EXISTS {TABLES} CASCADE"))
        await s.execute(text("DROP FUNCTION IF EXISTS tsp_audit_log_immutable() CASCADE"))


async def run_as_app_role(db) -> Callable[[], None]:
    """Make every transaction on ``db`` run as ``tsp_cms_app``, an ordinary role, as production should:
    superusers (which the tests connect as) skip row-level security, so a missing scope call would
    otherwise pass here and fail live. Returns the function that switches it off again."""
    async with db.session() as s:
        await s.execute(
            text(
                f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='{APP_ROLE}') "
                f"THEN CREATE ROLE {APP_ROLE} NOLOGIN; END IF; END $$"
            )
        )
        for kind in ("TABLES", "SEQUENCES"):
            await s.execute(text(f"GRANT ALL ON ALL {kind} IN SCHEMA public TO {APP_ROLE}"))

    def as_app_role(conn) -> None:
        conn.exec_driver_sql(f"SET LOCAL ROLE {APP_ROLE}")

    event.listen(db.engine.sync_engine, "begin", as_app_role)
    return lambda: event.remove(db.engine.sync_engine, "begin", as_app_role)
