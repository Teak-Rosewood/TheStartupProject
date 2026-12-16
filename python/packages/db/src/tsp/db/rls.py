"""Row-level security helpers: one org per transaction, enforced by Postgres.

A table protected with :func:`org_policy_sql` shows a session only the rows of the organization set
with :func:`scope_org` in the current transaction. Maintenance work that must see every organization
(deadline sweeps, account erasure, the staff console) says so with :func:`scope_all_orgs`.

This is defence in depth on top of the ``org_id`` filters every query already has. Postgres does
not apply it to superusers or roles with ``BYPASSRLS``, so run the app as an ordinary role.
Settings are transaction-local (``set_config(..., true)``): call the helper again after a commit.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

ORG_SETTING = "app.org_id"
SCOPE_SETTING = "app.org_scope"


async def scope_org(session: AsyncSession, org_id: str) -> None:
    """Rows of ``org_id`` only, for the rest of this transaction."""
    await session.execute(
        text("SELECT set_config(:k, :o, true), set_config(:s, '', true)"),
        {"k": ORG_SETTING, "o": org_id, "s": SCOPE_SETTING},
    )


async def scope_all_orgs(session: AsyncSession) -> None:
    """Every organization's rows, for the rest of this transaction. Only for maintenance code."""
    await session.execute(text("SELECT set_config(:s, 'all', true)"), {"s": SCOPE_SETTING})


async def rescope_org(session: AsyncSession, org_id: str) -> None:
    """:func:`scope_org`, after writing pending changes so they are checked under the scope they
    were made in. Use this rather than :func:`scope_org` in code that may move between
    organizations within one transaction."""
    await session.flush()
    await scope_org(session, org_id)


async def rescope_all_orgs(session: AsyncSession) -> None:
    """:func:`scope_all_orgs`, after writing pending changes."""
    await session.flush()
    await scope_all_orgs(session)


async def adopt_org(session: AsyncSession, model: Any, key: Any) -> Any:
    """The row of ``model`` at ``key`` in any organization, with the transaction then scoped to the
    row's own ``org_id``. ``None`` when there is no such row, and the transaction then sees no
    organization at all. For lookups by an id that already belongs to one organization."""
    await rescope_all_orgs(session)
    row = await session.get(model, key)
    await scope_org(session, row.org_id if row is not None else "")
    return row


async def _current_scope(session: AsyncSession) -> tuple[str, str]:
    row = (
        await session.execute(
            text("SELECT current_setting(:k, true), current_setting(:s, true)"),
            {"k": ORG_SETTING, "s": SCOPE_SETTING},
        )
    ).one()
    return row[0] or "", row[1] or ""


async def _restore_scope(session: AsyncSession, before: tuple[str, str]) -> None:
    await session.flush()
    await session.execute(
        text("SELECT set_config(:k, :o, true), set_config(:s, :a, true)"),
        {"k": ORG_SETTING, "o": before[0], "s": SCOPE_SETTING, "a": before[1]},
    )


@asynccontextmanager
async def org_scope(session: AsyncSession, org_id: str) -> AsyncIterator[None]:
    """Scope to ``org_id`` for the block, then put back whatever scope the caller had. For a
    module that writes a row for another module's caller (a usage record, say) without changing
    what the caller's own queries see. The caller's scope is not restored if the block raises."""
    before = await _current_scope(session)
    await rescope_org(session, org_id)
    yield
    await _restore_scope(session, before)


@asynccontextmanager
async def all_orgs_scope(session: AsyncSession) -> AsyncIterator[None]:
    """Every organization for the block, then the caller's scope again: :func:`org_scope` for
    maintenance work (a payment gateway's webhook, a staff refund) that a caller may run in the
    middle of its own organization's transaction. Not restored if the block raises."""
    before = await _current_scope(session)
    await rescope_all_orgs(session)
    yield
    await _restore_scope(session, before)


def scope_engine_to_all_orgs(engine: AsyncEngine) -> None:
    """Make every transaction on ``engine`` see all organizations (the staff console's engine)."""

    @event.listens_for(engine.sync_engine, "begin")
    def _all(conn: Any) -> None:
        conn.exec_driver_sql(f"SELECT set_config('{SCOPE_SETTING}', 'all', true)")


def org_policy_sql(table: str, using: str | None = None) -> list[str]:
    """Statements for a migration that turn on row-level security for ``table``.

    By default rows match on the table's own ``org_id``. Pass ``using`` for a child table without
    one, for example ``"EXISTS (SELECT 1 FROM parent p WHERE p.id = parent_id)"``, which inherits the
    parent's policy."""
    match = using or f"org_id = current_setting('{ORG_SETTING}', true)"
    rule = f"(current_setting('{SCOPE_SETTING}', true) = 'all' OR {match})"
    return [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
        f"CREATE POLICY org_isolation ON {table} USING {rule} WITH CHECK {rule}",
    ]


def drop_org_policy_sql(table: str) -> list[str]:
    return [
        f"DROP POLICY IF EXISTS org_isolation ON {table}",
        f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY",
        f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY",
    ]
