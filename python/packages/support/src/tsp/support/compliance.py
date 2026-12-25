from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.db import all_orgs_scope

from .models import Ticket, TicketMessage

ERASED = "erased"


def register_with_compliance(compliance: Any) -> None:
    """Include a person's tickets in their data export, and remove them on account deletion.

    Tickets they opened are deleted with their messages. Messages they wrote on tickets opened by
    someone else are kept for that ticket's thread, with the author and text removed."""

    async def export(session: AsyncSession, sub: str) -> dict[str, Any]:
        async with all_orgs_scope(session):
            tickets = (
                (
                    await session.execute(
                        select(Ticket).where(Ticket.requester == sub).order_by(Ticket.created_at)
                    )
                )
                .scalars()
                .all()
            )
            out = []
            for t in tickets:
                msgs = (
                    await session.execute(
                        select(TicketMessage)
                        .where(TicketMessage.ticket_id == t.id, TicketMessage.kind != "note")
                        .order_by(TicketMessage.id)
                    )
                ).scalars()
                out.append(
                    {
                        "id": t.id,
                        "subject": t.subject,
                        "status": t.status,
                        "created_at": t.created_at,
                        "messages": [
                            {"from": m.kind, "at": m.created_at, "body": m.body} for m in msgs
                        ],
                    }
                )
            return {"tickets": out}

    async def erase(session: AsyncSession, sub: str) -> None:
        async with all_orgs_scope(session):
            await session.execute(delete(Ticket).where(Ticket.requester == sub))
            await session.execute(
                update(TicketMessage)
                .where(TicketMessage.author == sub)
                .values(author=ERASED, body="[removed at the author's request]")
            )

    compliance.register_exporter("support", export)
    compliance.register_eraser("support", erase)
