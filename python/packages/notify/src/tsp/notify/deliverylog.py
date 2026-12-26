"""The email delivery log for staff: search sent and failed mail, replay what failed, and manage
the suppression list. Uses the existing ``emails`` outbox and ``email_suppressions`` tables, so
there is no migration."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.audit import Actor, record
from tsp.jobs import enqueue

from .mailer import SEND_JOB, Notifier
from .models import Email, Suppression

STATUSES = ("queued", "sent", "suppressed", "failed")
REASONS = ("bounce", "complaint", "unsubscribed")


def _row(m: Email) -> dict[str, Any]:
    return {
        "id": m.id,
        "to": m.to_addr,
        "template": m.template,
        "category": m.category,
        "status": m.status,
        "error": m.error,
        "provider_message_id": m.provider_message_id,
        "created_at": m.created_at,
        "sent_at": m.sent_at,
    }


async def delivery_log(
    session: AsyncSession,
    *,
    to: str | None = None,
    status: str | None = None,
    template: str | None = None,
    offset: int = 0,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Newest first; ``offset`` pages (messages queued in one transaction share a time, so a time cursor would skip some). The message context
    (which may hold personal data) is never part of the log."""
    if status is not None and status not in STATUSES:
        raise ValueError(f"status must be one of {', '.join(STATUSES)}")
    q = (
        select(Email)
        .order_by(Email.created_at.desc(), Email.id)
        .offset(max(0, offset))
        .limit(max(1, min(limit, 200)))
    )
    if to:
        q = q.where(Email.to_addr == to.strip().lower())
    if status:
        q = q.where(Email.status == status)
    if template:
        q = q.where(Email.template == template)
    return [_row(m) for m in (await session.scalars(q)).all()]


class ReplayRefused(ValueError):
    """The message cannot be sent again; the text says why."""


async def replay(
    session: AsyncSession, notifier: Notifier, email_id: str, *, actor: Actor | None = None
) -> str:
    """Send a ``failed`` message again, or a ``suppressed`` one whose recipient is no longer
    suppressed. The same row goes back to ``queued`` and a fresh delivery job is scheduled, so the
    log keeps one entry per message. A sent or queued message is never sent twice."""
    mail = (
        await session.execute(select(Email).where(Email.id == email_id).with_for_update())
    ).scalar_one_or_none()
    if mail is None:
        raise LookupError("email")
    if mail.status not in ("failed", "suppressed"):
        raise ReplayRefused(f"a {mail.status} message cannot be replayed")
    marketing = mail.category == "marketing"
    if await notifier.is_suppressed(session, mail.to_addr, marketing=marketing):
        raise ReplayRefused("the recipient is on the suppression list; remove them first")
    if marketing and not await notifier.marketing_allowed(session, mail.to_addr):
        raise ReplayRefused("the recipient has not agreed to marketing mail")
    before = mail.status
    mail.status, mail.error = "queued", None
    await enqueue(
        session,
        SEND_JOB,
        {"email_id": mail.id},
        unique_key=f"email:{mail.id}:replay:{uuid.uuid4().hex[:8]}",
    )
    if actor:
        await record(session, "email.replay", actor=actor, target=("email", mail.id), was=before)
    return mail.id


async def replay_failed(
    session: AsyncSession,
    notifier: Notifier,
    *,
    since: datetime | None = None,
    limit: int = 100,
    actor: Actor | None = None,
) -> dict[str, int]:
    """Replay recent ``failed`` messages (after an outage at the provider, say). Rows that cannot
    be replayed are counted as ``refused``."""
    q = select(Email.id).where(Email.status == "failed").order_by(Email.created_at).limit(limit)
    if since:
        q = q.where(Email.created_at >= since)
    done = refused = 0
    for email_id in (await session.scalars(q)).all():
        try:
            await replay(session, notifier, email_id, actor=actor)
            done += 1
        except ReplayRefused:
            refused += 1
    return {"replayed": done, "refused": refused}


async def list_suppressions(
    session: AsyncSession, *, reason: str | None = None, search: str | None = None, limit: int = 100
) -> list[dict[str, Any]]:
    q = (
        select(Suppression)
        .order_by(Suppression.created_at.desc(), Suppression.email)
        .limit(max(1, min(limit, 500)))
    )
    if reason:
        if reason not in REASONS:
            raise ValueError(f"reason must be one of {', '.join(REASONS)}")
        q = q.where(Suppression.reason == reason)
    if search:
        q = q.where(Suppression.email.startswith(search.strip().lower()))
    return [
        {"email": s.email, "reason": s.reason, "created_at": s.created_at}
        for s in (await session.scalars(q)).all()
    ]


async def remove_suppression(
    session: AsyncSession, email: str, *, actor: Actor, note: str | None = None
) -> bool:
    """Take an address off the list (for example after a mailbox was fixed). A later bounce puts
    it back. Returns False when it was not listed."""
    row = await session.get(Suppression, email.strip().lower())
    if row is None:
        return False
    was = row.reason
    await session.delete(row)
    await record(
        session,
        "email.suppression_removed",
        actor=actor,
        target=("email", row.email),
        was=was,
        note=note,
    )
    return True


class LogRow(BaseModel):
    id: str
    to: str
    template: str
    category: str
    status: str
    error: str | None
    provider_message_id: str | None
    created_at: datetime
    sent_at: datetime | None


class SuppressionRow(BaseModel):
    email: str
    reason: str
    created_at: datetime


class ReplayResult(BaseModel):
    email_id: str


class RemoveNote(BaseModel):
    note: str | None = None


def build_staff_router(
    notifier: Notifier, staff: Callable[..., Any], session: Callable[..., Any]
) -> APIRouter:
    """Routes under ``/staff/email``. ``staff`` is a dependency returning an object with ``.sub``."""
    r = APIRouter()

    @r.get("/staff/email/log")
    async def log(
        to: str | None = None,
        status: str | None = None,
        template: str | None = None,
        offset: int = Query(0, ge=0),
        limit: int = Query(50, ge=1, le=200),
        _u: Any = Depends(staff),
        s: AsyncSession = Depends(session),
    ) -> list[LogRow]:
        try:
            rows = await delivery_log(
                s, to=to, status=status, template=template, offset=offset, limit=limit
            )
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        return [LogRow(**x) for x in rows]

    @r.post("/staff/email/{email_id}/replay")
    async def replay_one(
        email_id: str, u: Any = Depends(staff), s: AsyncSession = Depends(session)
    ) -> ReplayResult:
        try:
            return ReplayResult(
                email_id=await replay(s, notifier, email_id, actor=Actor(u.sub, "staff"))
            )
        except LookupError as e:
            raise HTTPException(404, "not found") from e
        except ReplayRefused as e:
            raise HTTPException(409, str(e)) from e

    @r.get("/staff/email/suppressions")
    async def suppressions(
        reason: str | None = None,
        search: str | None = None,
        limit: int = Query(100, ge=1, le=500),
        _u: Any = Depends(staff),
        s: AsyncSession = Depends(session),
    ) -> list[SuppressionRow]:
        try:
            rows = await list_suppressions(s, reason=reason, search=search, limit=limit)
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        return [SuppressionRow(**x) for x in rows]

    @r.delete("/staff/email/suppressions/{email}", status_code=204)
    async def unsuppress(
        email: str,
        body: RemoveNote | None = None,
        u: Any = Depends(staff),
        s: AsyncSession = Depends(session),
    ) -> None:
        if not await remove_suppression(
            s, email, actor=Actor(u.sub, "staff"), note=body.note if body else None
        ):
            raise HTTPException(404, "not found")

    return r
