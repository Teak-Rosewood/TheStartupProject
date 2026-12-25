from __future__ import annotations

import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.audit import Actor, record
from tsp.db import all_orgs_scope, org_scope

from .models import PRIORITIES, STATUSES, Ticket, TicketMessage

DEFAULT_TARGETS: Mapping[str, timedelta] = {
    "urgent": timedelta(hours=1),
    "high": timedelta(hours=4),
    "normal": timedelta(hours=24),
    "low": timedelta(hours=72),
}


@dataclass(frozen=True)
class Policy:
    """How quickly staff should first answer a ticket, by priority."""

    first_response: Mapping[str, timedelta] = field(default_factory=lambda: dict(DEFAULT_TARGETS))
    close_solved_after: timedelta = timedelta(days=7)  # solved tickets become closed after this

    def __post_init__(self) -> None:
        missing = set(PRIORITIES) - set(self.first_response)
        if missing:
            raise ValueError(f"first_response needs a target for: {', '.join(sorted(missing))}")


@dataclass(frozen=True)
class Thread:
    ticket: Ticket
    messages: list[TicketMessage]


def _now() -> datetime:
    return datetime.now(UTC)


def _clean_tags(tags: list[str] | None) -> list[str]:
    out: list[str] = []
    for t in tags or []:
        t = t.strip().lower()
        if t and len(t) <= 40 and t not in out:
            out.append(t)
    return out[:10]


class Support:
    """The support desk. Customer methods take the organization and stay inside it; staff methods
    (``queue``, ``staff_reply``, ``assign`` ...) work across organizations and write an audit row.
    Methods flush but do not commit: the caller owns the transaction."""

    def __init__(self, policy: Policy | None = None, clock: Any = _now):
        self.policy = policy or Policy()
        self._clock = clock

    # --- customer side -------------------------------------------------------------------------

    async def open_ticket(
        self,
        session: AsyncSession,
        org_id: str,
        requester: str,
        subject: str,
        body: str,
        *,
        priority: str = "normal",
        tags: list[str] | None = None,
    ) -> Ticket:
        subject, body = subject.strip(), body.strip()
        if not subject or len(subject) > 200:
            raise ValueError("a subject of 1 to 200 characters is required")
        if not body or len(body) > 20_000:
            raise ValueError("a message of 1 to 20,000 characters is required")
        if priority not in PRIORITIES:
            raise ValueError(f"priority must be one of {', '.join(PRIORITIES)}")
        now = self._clock()
        ticket = Ticket(
            id=f"tk_{secrets.token_urlsafe(9)}",
            org_id=org_id,
            requester=requester,
            subject=subject,
            priority=priority,
            tags=_clean_tags(tags),
            created_at=now,
            updated_at=now,
            respond_by=now + self.policy.first_response[priority],
        )
        async with org_scope(session, org_id):
            session.add(ticket)
            await session.flush()
            session.add(
                TicketMessage(
                    ticket_id=ticket.id,
                    org_id=org_id,
                    author=requester,
                    kind="customer",
                    body=body,
                    created_at=now,
                )
            )
            await session.flush()
        return ticket

    async def customer_reply(
        self, session: AsyncSession, org_id: str, ticket_id: str, author: str, body: str
    ) -> TicketMessage:
        """A reply from the customer. It reopens a pending or solved ticket; a closed one is final."""
        body = body.strip()
        if not body or len(body) > 20_000:
            raise ValueError("a message of 1 to 20,000 characters is required")
        async with org_scope(session, org_id):
            ticket = await self._get(session, ticket_id, org_id)
            if ticket.status == "closed":
                raise ValueError("this ticket is closed; open a new one")
            now = self._clock()
            msg = TicketMessage(
                ticket_id=ticket.id,
                org_id=org_id,
                author=author,
                kind="customer",
                body=body,
                created_at=now,
            )
            session.add(msg)
            if ticket.status in ("pending", "solved"):
                ticket.status, ticket.solved_at = "open", None
            ticket.updated_at = now
            await session.flush()
        return msg

    async def thread(
        self, session: AsyncSession, org_id: str, ticket_id: str, *, staff: bool = False
    ) -> Thread:
        """A ticket with its messages. Internal notes are included only for ``staff=True``."""
        async with org_scope(session, org_id):
            ticket = await self._get(session, ticket_id, org_id)
            return Thread(ticket, await self._messages(session, ticket.id, staff))

    async def list_for_org(
        self,
        session: AsyncSession,
        org_id: str,
        *,
        requester: str | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> list[Ticket]:
        stmt = select(Ticket).where(Ticket.org_id == org_id)
        if requester:
            stmt = stmt.where(Ticket.requester == requester)
        if status:
            stmt = stmt.where(Ticket.status == status)
        async with org_scope(session, org_id):
            rows = await session.execute(stmt.order_by(Ticket.updated_at.desc()).limit(limit))
            return list(rows.scalars())

    # --- staff side ----------------------------------------------------------------------------

    async def queue(
        self,
        session: AsyncSession,
        *,
        status: str | None = None,
        assignee: str | None = None,
        unassigned: bool = False,
        overdue: bool = False,
        limit: int = 100,
    ) -> list[Ticket]:
        """Tickets across organizations: open ones first, most urgent and most overdue on top."""
        stmt = select(Ticket)
        if status:
            stmt = stmt.where(Ticket.status == status)
        else:
            stmt = stmt.where(Ticket.status.in_(("open", "pending")))
        if assignee:
            stmt = stmt.where(Ticket.assignee == assignee)
        if unassigned:
            stmt = stmt.where(Ticket.assignee.is_(None))
        if overdue:
            stmt = stmt.where(
                Ticket.first_response_at.is_(None),
                Ticket.status == "open",
                Ticket.respond_by < self._clock(),
            )
        async with all_orgs_scope(session):
            rows = await session.execute(stmt.order_by(Ticket.respond_by).limit(limit))
            return list(rows.scalars())

    async def staff_thread(self, session: AsyncSession, ticket_id: str) -> Thread:
        async with all_orgs_scope(session):
            ticket = await self._get(session, ticket_id)
            return Thread(ticket, await self._messages(session, ticket.id, True))

    async def staff_reply(
        self,
        session: AsyncSession,
        ticket_id: str,
        body: str,
        *,
        actor: Actor,
        internal: bool = False,
        status: str | None = None,
        request: Any = None,
    ) -> TicketMessage:
        """Answer the customer, or with ``internal=True`` leave a note only staff can read.

        A customer-visible reply starts the clock-stopping first response and moves the ticket to
        ``pending`` (waiting for the customer) unless ``status`` says otherwise."""
        body = body.strip()
        if not body or len(body) > 20_000:
            raise ValueError("a message of 1 to 20,000 characters is required")
        if status is not None and status not in STATUSES:
            raise ValueError(f"status must be one of {', '.join(STATUSES)}")
        async with all_orgs_scope(session):
            ticket = await self._get(session, ticket_id)
            if ticket.status == "closed" and not internal:
                raise ValueError("this ticket is closed")
            now = self._clock()
            msg = TicketMessage(
                ticket_id=ticket.id,
                org_id=ticket.org_id,
                author=actor.sub or "staff",
                kind="note" if internal else "staff",
                body=body,
                created_at=now,
            )
            session.add(msg)
            ticket.updated_at = now
            if not internal:
                if ticket.first_response_at is None:
                    ticket.first_response_at = now
                self._move(ticket, status or "pending", now)
            elif status:
                self._move(ticket, status, now)
            await session.flush()
            await record(
                session,
                "support.note" if internal else "support.reply",
                actor=actor,
                target=("ticket", ticket.id),
                request=request,
                org_id=ticket.org_id,
            )
        return msg

    async def assign(
        self,
        session: AsyncSession,
        ticket_id: str,
        assignee: str | None,
        *,
        actor: Actor,
        request: Any = None,
    ) -> Ticket:
        async with all_orgs_scope(session):
            ticket = await self._get(session, ticket_id)
            before, ticket.assignee = ticket.assignee, assignee
            ticket.updated_at = self._clock()
            await session.flush()
            await record(
                session,
                "support.assigned",
                actor=actor,
                target=("ticket", ticket.id),
                request=request,
                org_id=ticket.org_id,
                change={"from": before, "to": assignee},
            )
        return ticket

    async def set_status(
        self,
        session: AsyncSession,
        ticket_id: str,
        status: str,
        *,
        actor: Actor,
        request: Any = None,
    ) -> Ticket:
        if status not in STATUSES:
            raise ValueError(f"status must be one of {', '.join(STATUSES)}")
        async with all_orgs_scope(session):
            ticket = await self._get(session, ticket_id)
            before = ticket.status
            self._move(ticket, status, self._clock())
            await session.flush()
            await record(
                session,
                "support.status",
                actor=actor,
                target=("ticket", ticket.id),
                request=request,
                org_id=ticket.org_id,
                change={"from": before, "to": status},
            )
        return ticket

    async def set_priority(
        self,
        session: AsyncSession,
        ticket_id: str,
        priority: str,
        *,
        actor: Actor,
        request: Any = None,
    ) -> Ticket:
        """Change the priority. Until someone has answered, the response target follows it."""
        if priority not in PRIORITIES:
            raise ValueError(f"priority must be one of {', '.join(PRIORITIES)}")
        async with all_orgs_scope(session):
            ticket = await self._get(session, ticket_id)
            before, ticket.priority = ticket.priority, priority
            if ticket.first_response_at is None:
                ticket.respond_by = ticket.created_at + self.policy.first_response[priority]
            ticket.updated_at = self._clock()
            await session.flush()
            await record(
                session,
                "support.priority",
                actor=actor,
                target=("ticket", ticket.id),
                request=request,
                org_id=ticket.org_id,
                change={"from": before, "to": priority},
            )
        return ticket

    async def close_stale_solved(self, session: AsyncSession) -> int:
        """Close tickets solved longer than ``policy.close_solved_after`` ago. Run it from a job."""
        cutoff = self._clock() - self.policy.close_solved_after
        async with all_orgs_scope(session):
            rows = await session.execute(
                select(Ticket).where(and_(Ticket.status == "solved", Ticket.solved_at < cutoff))
            )
            tickets = list(rows.scalars())
            for t in tickets:
                t.status, t.updated_at = "closed", self._clock()
            await session.flush()
        return len(tickets)

    async def stats(self, session: AsyncSession) -> dict[str, Any]:
        """Counts by status, tickets past their response target, and the mean time to first answer."""
        now = self._clock()
        async with all_orgs_scope(session):
            by_status = dict(
                (
                    await session.execute(
                        select(Ticket.status, func.count()).group_by(Ticket.status)
                    )
                ).all()
            )
            overdue = (
                await session.execute(
                    select(func.count()).where(
                        Ticket.status == "open",
                        Ticket.first_response_at.is_(None),
                        Ticket.respond_by < now,
                    )
                )
            ).scalar_one()
            mean = (
                await session.execute(
                    select(
                        func.avg(
                            func.extract("epoch", Ticket.first_response_at - Ticket.created_at)
                        )
                    ).where(Ticket.first_response_at.is_not(None))
                )
            ).scalar_one()
        return {
            "by_status": {s: int(by_status.get(s, 0)) for s in STATUSES},
            "overdue": int(overdue),
            "mean_first_response_seconds": float(mean) if mean is not None else None,
        }

    # --- helpers -------------------------------------------------------------------------------

    @staticmethod
    def _move(ticket: Ticket, status: str, now: datetime) -> None:
        ticket.status = status
        ticket.solved_at = (ticket.solved_at or now) if status in ("solved", "closed") else None
        ticket.updated_at = now

    @staticmethod
    async def _get(session: AsyncSession, ticket_id: str, org_id: str | None = None) -> Ticket:
        stmt = select(Ticket).where(Ticket.id == ticket_id)
        if org_id is not None:
            stmt = stmt.where(Ticket.org_id == org_id)
        ticket = (await session.execute(stmt)).scalar_one_or_none()
        if ticket is None:
            raise LookupError("no such ticket")
        return ticket

    @staticmethod
    async def _messages(session: AsyncSession, ticket_id: str, staff: bool) -> list[TicketMessage]:
        stmt = select(TicketMessage).where(TicketMessage.ticket_id == ticket_id)
        if not staff:
            stmt = stmt.where(TicketMessage.kind != "note")
        return list((await session.execute(stmt.order_by(TicketMessage.id))).scalars())
