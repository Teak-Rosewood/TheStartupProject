"""A scratch database, its migrations, and an ordinary role to run the tests as."""

from __future__ import annotations

import asyncio
import re
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import create_async_engine
from tsp.db import Database, normalize_url, upgrade

_NAME = re.compile(r"^[a-z][a-z0-9_]{0,62}$")


def url_for(base_url: str, name: str) -> str:
    """``base_url`` with its database name replaced by ``name``."""
    return base_url.rsplit("/", 1)[0] + "/" + name


async def scratch_database(base_url: str, name: str) -> str:
    """Drop and create database ``name`` on the server ``base_url`` points at; returns its URL.

    Raises the driver's error when the server cannot be reached, so a suite can skip on it."""
    if not _NAME.match(name):
        raise ValueError(f"database name {name!r} must be lower case letters, digits and _")
    engine = create_async_engine(normalize_url(base_url), isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as c:
            await c.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
            await c.execute(text(f"CREATE DATABASE {name} TEMPLATE template0"))
    finally:
        await engine.dispose()
    return url_for(base_url, name)


async def migrated_database(base_url: str, name: str, modules: Sequence[str]) -> str:
    """:func:`scratch_database`, then the migrations of ``modules`` (``["tsp.audit", ...]``)."""
    url = await scratch_database(base_url, name)
    folder = Path(tempfile.mkdtemp()) / "migrations"
    (folder / "versions").mkdir(parents=True)
    (folder / "env.py").write_text("from tsp.db import run_alembic_env\nrun_alembic_env(None)\n")
    (folder / "script.py.mako").write_text("")
    await asyncio.to_thread(upgrade, url, folder, modules=list(modules))
    return url


async def app_role(db: Database, role: str = "tsp_test_app") -> Callable[[], None]:
    """Run every transaction on ``db`` as an ordinary role, as production does.

    Tests connect as a superuser, which Postgres exempts from row-level security, so a missing
    scope call would pass there and leak live. Returns the function that switches it off again."""
    if not _NAME.match(role):
        raise ValueError(f"role {role!r} must be lower case letters, digits and _")
    async with db.session() as s:
        await s.execute(
            text(
                f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='{role}') "
                f"THEN CREATE ROLE {role} NOLOGIN; END IF; END $$"
            )
        )
        await s.execute(text(f"GRANT USAGE ON SCHEMA public TO {role}"))
        for kind in ("TABLES", "SEQUENCES"):
            await s.execute(text(f"GRANT ALL ON ALL {kind} IN SCHEMA public TO {role}"))

    def switch(conn) -> None:  # type: ignore[no-untyped-def]
        conn.exec_driver_sql(f"SET LOCAL ROLE {role}")

    event.listen(db.engine.sync_engine, "begin", switch)
    return lambda: event.remove(db.engine.sync_engine, "begin", switch)
