"""The application's own database role: an ordinary login, so row-level security binds.

Postgres skips row-level security for superusers and ``BYPASSRLS`` roles, and the user a database
is created with is one of those. So the app connects as a separate role that may read and write
rows but owns nothing and changes no schema, while migrations keep running as the owner.

:func:`provision_app_role` creates or updates that role from the owner's connection: a login
with the given password, never a superuser or ``BYPASSRLS``, with ``SELECT, INSERT, UPDATE,
DELETE`` on tables and ``USAGE, SELECT, UPDATE`` on sequences in ``public`` (now, and for tables the
owner creates later) and nothing else. It is idempotent: run it after every migration
(``tsp-db migrate --app-url``, or the API's migrate on start), so new tables and a rotated password
are picked up. :func:`role_problems` says whether a connection would bypass the policies.
"""

from __future__ import annotations

import asyncio
import re

from sqlalchemy import make_url, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from .engine import normalize_url

ROLE_NAME = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
# Passed as a transaction-local setting, so the password never becomes part of a SQL string.
_PASSWORD_SETTING = "tsp.app_role_password"
_TABLE_PRIVILEGES = "SELECT, INSERT, UPDATE, DELETE"
_SEQUENCE_PRIVILEGES = "USAGE, SELECT, UPDATE"
# The app reads the schema version (health checks, tools) but never moves it.
_READ_ONLY_TABLES = ("alembic_version",)


class AppRoleError(ValueError):
    """The app role cannot be provisioned as asked (bad name, same as the owner, or privileged)."""


def role_of(url: str) -> tuple[str, str | None]:
    """User name and password in a database URL."""
    u = make_url(normalize_url(url))
    if not u.username:
        raise AppRoleError("the database URL has no user name")
    return u.username, u.password


def url_as(url: str, user: str, password: str) -> str:
    """``url`` with another user and password, e.g. the app role's URL from the owner's."""
    u = make_url(url).set(username=user, password=password)
    return u.render_as_string(hide_password=False)


def _statements(role: str) -> list[str]:
    q = f'"{role}"'
    return [
        # Create or update in one block: the role may already exist from an earlier deploy.
        f"""DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN
    EXECUTE format('CREATE ROLE %I LOGIN PASSWORD %L', '{role}',
                   current_setting('{_PASSWORD_SETTING}'));
  ELSE
    EXECUTE format('ALTER ROLE %I LOGIN PASSWORD %L', '{role}',
                   current_setting('{_PASSWORD_SETTING}'));
  END IF;
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO %I', current_database(), '{role}');
END $$""",
        f"GRANT USAGE ON SCHEMA public TO {q}",
        f"GRANT {_TABLE_PRIVILEGES} ON ALL TABLES IN SCHEMA public TO {q}",
        f"GRANT {_SEQUENCE_PRIVILEGES} ON ALL SEQUENCES IN SCHEMA public TO {q}",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT {_TABLE_PRIVILEGES} ON TABLES TO {q}",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT {_SEQUENCE_PRIVILEGES} ON SEQUENCES TO {q}",
        *(
            f"""DO $$ BEGIN
  IF to_regclass('public.{t}') IS NOT NULL THEN
    REVOKE INSERT, UPDATE, DELETE ON public.{t} FROM {q};
  END IF;
END $$"""
            for t in _READ_ONLY_TABLES
        ),
    ]


def provision_app_role_sync(conn: Connection, role: str, password: str) -> None:
    """:func:`provision_app_role` on an open owner connection (inside its transaction)."""
    if not ROLE_NAME.match(role):
        raise AppRoleError(f"app role {role!r} must be lower case letters, digits and _")
    if not password:
        raise AppRoleError("the app role needs a password")
    owner = conn.execute(text("SELECT current_user")).scalar_one()
    if owner == role:
        raise AppRoleError(
            f"the app connects as {role!r}, the same role that runs migrations; "
            "give it a role of its own"
        )
    conn.execute(text("SELECT set_config(:k, :p, true)"), {"k": _PASSWORD_SETTING, "p": password})
    for sql in _statements(role):
        conn.execute(text(sql))
    problems = _problems(conn, role)
    if problems:
        raise AppRoleError(
            f"app role {role!r} {' and '.join(problems)}; row-level security would not bind"
        )


def _problems(conn: Connection, role: str) -> list[str]:
    row = conn.execute(
        text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = :r"), {"r": role}
    ).one_or_none()
    if row is None:
        return ["does not exist"]
    return [p for p, bad in (("is a superuser", row[0]), ("has BYPASSRLS", row[1])) if bad]


def provision_app_role(owner_url: str, app_url: str) -> str:
    """Create or update the role ``app_url`` logs in as, from the owner's ``owner_url``.

    Returns the role name. Raises :class:`AppRoleError` when the two URLs name the same user or the
    role ends up a superuser or ``BYPASSRLS`` (which only a superuser could have given it)."""
    role, password = role_of(app_url)
    engine = create_async_engine(normalize_url(owner_url), poolclass=NullPool, hide_parameters=True)

    async def go() -> None:
        try:
            async with engine.begin() as conn:
                await conn.run_sync(provision_app_role_sync, role, password or "")
        finally:
            await engine.dispose()

    asyncio.run(go())
    return role


async def role_problems(conn: AsyncConnection) -> list[str]:
    """Why the role behind ``conn`` would skip row-level security (empty when it would not)."""
    role = (await conn.execute(text("SELECT current_user"))).scalar_one()
    return await conn.run_sync(_problems, role)
