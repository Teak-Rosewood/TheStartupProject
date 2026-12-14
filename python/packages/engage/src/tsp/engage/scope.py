"""Row-level security scope for the engage tables (migration ``engage_0003``).

Every engage table shows a transaction only the organization it is scoped to. Each public method
sets the scope its own queries need before it runs them, so callers never have to:

- a method that takes ``org_id`` scopes to that organization;
- a lookup by an id that already belongs to one organization (a poll, a take, a read receipt) finds
  the row and then scopes to the row's own organization;
- a reader's own history across publishers, account export and erasure, and the retention job see
  every organization and filter on the reader or the rule instead.

Pending changes are flushed before the scope moves, so they are written under the scope they were
made in.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from tsp.db import scope_all_orgs, scope_org


async def scope(session: AsyncSession, org_id: str) -> None:
    await session.flush()
    await scope_org(session, org_id)


async def scope_all(session: AsyncSession) -> None:
    await session.flush()
    await scope_all_orgs(session)


async def adopt(session: AsyncSession, model: Any, key: Any) -> Any:
    """The row of ``model`` at ``key`` in any organization, with the transaction then scoped to the
    row's organization; ``None`` (and no scope) when there is no such row."""
    await scope_all(session)
    row = await session.get(model, key)
    if row is not None:
        await scope_org(session, row.org_id)
    else:
        await scope_org(session, "")
    return row
