"""Data retention: how long each class of data stays, and the job that removes what is older.

A class is a table, the timestamp column that says how old a row is, a default number of days
and an optional extra condition. Classes live in code (so table and column names never come from
a request); the ``retention_policies`` table only changes the number of days or switches a class
off. ``purge`` with ``dry_run=True`` (the default) counts what would go and deletes nothing.
Append-only records (``audit_log``, ``evidence``) refuse to be classes: their triggers forbid
deleting, and their schedule is archiving, not purging.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import CursorResult, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.db import all_orgs_scope

from .models import RetentionPolicy

log = logging.getLogger("tsp.compliance")

_IDENT = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
PROTECTED = frozenset({"audit_log", "evidence", "consents", "data_requests", "retention_policies"})
MIN_DAYS = 1
BATCH = 5000
PURGE = "compliance.purge_retention"


@dataclass(frozen=True)
class RetentionClass:
    """``where`` is a fixed SQL condition for rows that may go (for example ``status = 'done'``);
    it is written in code, never taken from a request. ``key`` is the primary key column used to
    delete in batches."""

    name: str
    table: str
    column: str
    days: int
    where: str | None = None
    key: str = "id"

    def __post_init__(self) -> None:
        for ident in (self.table, self.column, self.key):
            if not _IDENT.match(ident):
                raise ValueError(f"{ident!r} is not a plain table or column name")
        if self.table in PROTECTED:
            raise ValueError(
                f"{self.table} is append-only or proof of compliance and is never purged"
            )
        if self.days < MIN_DAYS:
            raise ValueError("retention must be at least one day")


# The schedule in docs/legal/data-retention.md, for the tables the kit owns.
DEFAULT_CLASSES: tuple[RetentionClass, ...] = (
    RetentionClass("analytics_events", "events", "ts", 400),
    RetentionClass("ai_usage_records", "usage_records", "ts", 395),
)


async def _exists(session: AsyncSession, table: str) -> bool:
    return bool(
        (
            await session.execute(text("SELECT to_regclass(:t) IS NOT NULL"), {"t": table})
        ).scalar_one()
    )


async def policies(
    session: AsyncSession, classes: tuple[RetentionClass, ...] = DEFAULT_CLASSES
) -> list[dict[str, Any]]:
    """Each class with its effective days, whether it is on, and its last run."""
    found = {p.data_class: p for p in (await session.scalars(select(RetentionPolicy))).all()}
    out = []
    for c in classes:
        p = found.get(c.name)
        out.append(
            {
                "data_class": c.name,
                "table": c.table,
                "default_days": c.days,
                "days": p.days if p and p.days else c.days,
                "enabled": p.enabled if p else True,
                "last_run_at": p.last_run_at if p else None,
                "last_deleted": p.last_deleted if p else None,
            }
        )
    return out


async def set_policy(
    session: AsyncSession,
    data_class: str,
    *,
    days: int | None = None,
    enabled: bool = True,
    classes: tuple[RetentionClass, ...] = DEFAULT_CLASSES,
) -> None:
    """Change one class's retention (``days=None`` restores the default) or switch its purge off."""
    if data_class not in {c.name for c in classes}:
        raise ValueError(f"unknown data class {data_class!r}")
    if days is not None and days < MIN_DAYS:
        raise ValueError("retention must be at least one day")
    row = await session.get(RetentionPolicy, data_class)
    if row is None:
        session.add(RetentionPolicy(data_class=data_class, days=days, enabled=enabled))
    else:
        row.days, row.enabled, row.updated_at = days, enabled, datetime.now(UTC)
    await session.flush()


async def purge(
    session: AsyncSession,
    *,
    classes: tuple[RetentionClass, ...] = DEFAULT_CLASSES,
    dry_run: bool = True,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Remove (or with ``dry_run``, count) rows older than each enabled class's retention. Returns
    one entry per class: ``{"data_class", "cutoff", "rows", "skipped"}``. A class whose table does
    not exist in this deployment, or that was switched off, is skipped. Deletion runs in batches so
    one run never holds a long lock; the next run continues where this stopped."""
    now = now or datetime.now(UTC)
    found = {p.data_class: p for p in (await session.scalars(select(RetentionPolicy))).all()}
    results: list[dict[str, Any]] = []
    async with all_orgs_scope(session):
        for c in classes:
            p = found.get(c.name)
            days = p.days if p and p.days else c.days
            cutoff = now - timedelta(days=days)
            item: dict[str, Any] = {
                "data_class": c.name,
                "cutoff": cutoff,
                "rows": 0,
                "skipped": None,
            }
            if p is not None and not p.enabled:
                item["skipped"] = "switched off"
            elif not await _exists(session, c.table):
                item["skipped"] = "no such table"
            else:
                cond = f"{c.column} < :cutoff" + (f" AND ({c.where})" if c.where else "")
                if dry_run:
                    q = f"SELECT count(*) FROM {c.table} WHERE {cond}"
                    item["rows"] = int(
                        (await session.execute(text(q), {"cutoff": cutoff})).scalar_one()
                    )
                else:
                    q = (
                        f"DELETE FROM {c.table} WHERE {c.key} IN "
                        f"(SELECT {c.key} FROM {c.table} WHERE {cond} LIMIT {BATCH})"
                    )
                    total = 0
                    while True:
                        n = cast(
                            CursorResult[Any], await session.execute(text(q), {"cutoff": cutoff})
                        ).rowcount
                        total += n
                        if n < BATCH:
                            break
                    item["rows"] = total
                    await _mark(session, c.name, now, total)
            results.append(item)
    if not dry_run:
        for r in results:
            if r["rows"]:
                log.info("retention: removed %s rows of %s", r["rows"], r["data_class"])
    return results


async def _mark(session: AsyncSession, name: str, now: datetime, deleted: int) -> None:
    row = await session.get(RetentionPolicy, name)
    if row is None:
        session.add(RetentionPolicy(data_class=name, last_run_at=now, last_deleted=deleted))
    else:
        row.last_run_at, row.last_deleted = now, deleted
    await session.flush()


def register_jobs(
    registry: Any,
    *,
    classes: tuple[RetentionClass, ...] = DEFAULT_CLASSES,
    every: str = "0 3 * * *",
    dry_run: bool = False,
) -> None:
    """Register the daily purge. Start with ``dry_run=True`` in a new deployment and read the log
    before turning deletion on."""

    @registry.job(PURGE)
    async def run(ctx: Any, payload: dict[str, Any]) -> None:
        for r in await purge(ctx.session, classes=classes, dry_run=dry_run):
            if dry_run and r["rows"]:
                log.info("retention (dry run): %s rows of %s would go", r["rows"], r["data_class"])

    registry.schedule("retention-purge", every, PURGE)
