"""Move a stream's cursor back so the next run reads old items again, and record who did it.

Replaying is safe: items whose content has not changed are not rewritten, and changed ones are
updated in place. Moving a cursor forward skips items, so that needs ``allow_forward``."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from tsp.audit import Actor
from tsp.audit import record as audit
from tsp.db import Database, scope_all_orgs

from .models import Cursor, Source
from .runner import RunResult, SourceRunner


class RewindError(Exception):
    pass


@dataclass(frozen=True)
class RewindPlan:
    source: str
    stream: str
    before: str | None
    after: str | None
    applied: bool
    forward: bool  # the new cursor is later than the old one


def _instant(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        d = datetime.fromisoformat(value)
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def is_forward(before: str | None, after: str | None) -> bool:
    """True when ``after`` is later than ``before``. Cursors that are not timestamps compare as text."""
    if before is None:
        return False  # nothing read yet: any value is a rewind or a no-op
    if after is None:
        return False
    b, a = _instant(before), _instant(after)
    if a is not None and b is not None:
        return a > b
    return after > before


async def rewind_cursor(
    db: Database,
    source_key: str,
    stream: str,
    to: str | None,
    *,
    actor: Actor,
    reason: str,
    dry_run: bool = True,
    allow_forward: bool = False,
) -> RewindPlan:
    """Set the cursor of ``stream`` to ``to`` (``None`` starts the stream from the beginning).

    With ``dry_run`` (the default) nothing is written. Otherwise the change and an audit row are
    committed together. ``reason`` is required so the audit row says why."""
    if not reason.strip():
        raise RewindError("give a reason; it goes in the audit log")
    if not stream:
        raise RewindError("give a stream")
    async with db.session() as s:
        await scope_all_orgs(s)
        src = (await s.execute(select(Source).where(Source.key == source_key))).scalar_one_or_none()
        if src is None:
            raise RewindError(f"no source {source_key!r}")
        row = await s.get(Cursor, (src.id, stream))
        before = row.value if row else None
        forward = is_forward(before, to)
        if forward and not allow_forward:
            raise RewindError(
                f"{to!r} is later than the current cursor {before!r}: that would skip items; "
                "pass allow_forward to do it anyway"
            )
        if not dry_run:
            cur = insert(Cursor).values(
                source_id=src.id, stream=stream, value=to, updated_at=datetime.now(UTC)
            )
            await s.execute(
                cur.on_conflict_do_update(
                    index_elements=["source_id", "stream"],
                    set_={"value": cur.excluded.value, "updated_at": cur.excluded.updated_at},
                )
            )
            await audit(
                s,
                "sources.cursor_rewound",
                actor=actor,
                target=("source", source_key),
                stream=stream,
                before=before,
                after=to,
                forward=forward,
                reason=reason,
            )
        return RewindPlan(source_key, stream, before, to, not dry_run, forward)


async def replay(
    runner: SourceRunner,
    source_key: str,
    stream: str,
    since: str | None,
    *,
    actor: Actor,
    reason: str,
    dry_run: bool = True,
    allow_forward: bool = False,
) -> tuple[RewindPlan, RunResult]:
    """Rewind to ``since`` and run the stream once. A dry run changes nothing: it reads from
    ``since`` and reports what a run would add or update."""
    plan = await rewind_cursor(
        runner.db,
        source_key,
        stream,
        since,
        actor=actor,
        reason=reason,
        dry_run=dry_run,
        allow_forward=allow_forward,
    )
    res = await runner.sync(source_key, stream, since if dry_run else None, dry_run=dry_run)
    return plan, res
