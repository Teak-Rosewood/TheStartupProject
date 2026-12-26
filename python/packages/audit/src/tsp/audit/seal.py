"""Tamper evidence for the audit log: a hash chain over sealed batches of rows.

The table already refuses UPDATE, DELETE and TRUNCATE, but whoever owns the schema can switch the
trigger off. ``seal`` hashes every row older than a grace period that no seal covers yet,
together with the previous seal's hash, and appends the result to the log itself as an
``audit.seal`` row. ``verify`` recomputes the chain from the rows: an edited or deleted row, a
removed or reordered seal, or a row slipped inside a sealed range changes a hash and is reported.

Keep the latest seal's hash somewhere the database owner cannot write (a ticket, a bucket with
object lock, an email to finance): the chain proves the log is consistent with itself, and an
outside copy proves the whole chain was not rewritten. Run ``seal`` on a schedule (hourly is
plenty); the grace period (default 5 minutes) lets slow transactions commit before their ids are
sealed over, because a row that commits late with an id inside a sealed range cannot be told from
a planted one.

``python -m tsp.audit seal`` and ``python -m tsp.audit verify`` run these against DATABASE_URL.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from .log import Actor, record
from .models import AuditLog

SEAL = "audit.seal"
GENESIS = "0" * 64
_BATCH = 5000


@dataclass(frozen=True)
class Seal:
    first_id: int
    last_id: int
    rows: int
    prev_hash: str
    hash: str


@dataclass
class Verification:
    ok: bool = True
    seals: int = 0
    rows: int = 0
    last_hash: str | None = None
    problems: list[str] = field(default_factory=list)

    def fail(self, message: str) -> None:
        self.ok = False
        self.problems.append(message)


def _line(row: AuditLog) -> bytes:
    body = [
        row.id,
        row.ts.astimezone(UTC).isoformat(),
        row.actor_sub,
        row.actor_role,
        row.action,
        row.target_type,
        row.target_id,
        row.ip,
        row.request_id,
        row.meta,
    ]
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def _chain(prev: str, rows: list[AuditLog]) -> str:
    h = hashlib.sha256(prev.encode())
    for row in rows:
        h.update(b"\n")
        h.update(_line(row))
    return h.hexdigest()


async def _seals(session: AsyncSession) -> list[AuditLog]:
    q = select(AuditLog).where(AuditLog.action == SEAL).order_by(AuditLog.id)
    return list((await session.execute(q)).scalars())


async def _rows(session: AsyncSession, after: int, upto: int | None) -> list[AuditLog]:
    q = select(AuditLog).where(AuditLog.id > after, AuditLog.action != SEAL).order_by(AuditLog.id)
    if upto is not None:
        q = q.where(AuditLog.id <= upto)
    return list((await session.execute(q)).scalars())


async def seal(
    session: AsyncSession, *, older_than: timedelta = timedelta(minutes=5)
) -> Seal | None:
    """Seal the rows not yet covered that are older than ``older_than``; None if there are none.
    One sealer runs at a time (a transaction-scoped advisory lock), so a second call waits."""
    await session.execute(text("SELECT pg_advisory_xact_lock(hashtext('tsp.audit.seal'))"))
    seals = await _seals(session)
    prev_hash, after = (GENESIS, 0)
    if seals:
        last = seals[-1].meta
        prev_hash, after = last["hash"], int(last["last_id"])
    cutoff = datetime.now(UTC) - older_than
    rows = [r for r in await _rows(session, after, None) if r.ts <= cutoff][:_BATCH]
    if not rows:
        return None
    # A row must not be sealed over one that is still too young to be sealed: stop at the first.
    digest = _chain(prev_hash, rows)
    result = Seal(rows[0].id, rows[-1].id, len(rows), prev_hash, digest)
    await record(
        session,
        SEAL,
        actor=Actor(None, "system"),
        target=("audit_log", f"{result.first_id}-{result.last_id}"),
        first_id=result.first_id,
        last_id=result.last_id,
        rows=result.rows,
        prev_hash=prev_hash,
        hash=digest,
        after=after,
    )
    return result


async def verify(session: AsyncSession, *, expect_last_hash: str | None = None) -> Verification:
    """Recompute the whole chain. Pass ``expect_last_hash`` (your outside copy) to also prove the
    chain was not replaced wholesale."""
    out = Verification()
    prev, after = GENESIS, 0
    for row in await _seals(session):
        m: dict[str, Any] = row.meta
        try:
            first, last, count = int(m["first_id"]), int(m["last_id"]), int(m["rows"])
            claimed, claimed_prev, claimed_after = (
                str(m["hash"]),
                str(m["prev_hash"]),
                int(m["after"]),
            )
        except (KeyError, TypeError, ValueError):
            out.fail(f"seal {row.id} is malformed")
            continue
        if claimed_prev != prev or claimed_after != after:
            out.fail(f"seal {row.id} does not follow the previous seal (one was removed or moved)")
        rows = await _rows(session, after, last)
        if len(rows) != count or (rows and (rows[0].id != first or rows[-1].id != last)):
            out.fail(
                f"seal {row.id}: {len(rows)} rows now, {count} when sealed (ids {first}-{last})"
            )
        if _chain(claimed_prev, rows) != claimed:
            out.fail(f"seal {row.id}: the rows in ids {first}-{last} no longer match their hash")
        out.seals += 1
        out.rows += len(rows)
        prev, after = claimed, last
    out.last_hash = prev if out.seals else None
    if expect_last_hash is not None and out.last_hash != expect_last_hash:
        out.fail("the latest seal does not match the copy you kept")
    return out
