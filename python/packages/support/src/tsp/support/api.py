from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.audit import Actor

from .models import Ticket, TicketMessage
from .service import Support, Thread


class NewTicket(BaseModel):
    subject: str = Field(max_length=200)
    body: str = Field(max_length=20_000)
    priority: str = "normal"
    tags: list[str] = []


class Reply(BaseModel):
    body: str = Field(max_length=20_000)


class StaffReply(Reply):
    internal: bool = False
    status: str | None = None


class Assign(BaseModel):
    assignee: str | None = None


class Change(BaseModel):
    status: str | None = None
    priority: str | None = None


class TicketOut(BaseModel):
    id: str
    org_id: str
    requester: str
    subject: str
    status: str
    priority: str
    assignee: str | None = None
    tags: list[str] = []
    created_at: datetime
    updated_at: datetime
    respond_by: datetime
    first_response_at: datetime | None = None
    solved_at: datetime | None = None

    @classmethod
    def of(cls, t: Ticket, *, staff: bool) -> TicketOut:
        out = cls.model_validate(t, from_attributes=True)
        if not staff:  # who is handling it, and the target we set ourselves, are internal
            out.assignee, out.respond_by = None, out.created_at
        return out


class MessageOut(BaseModel):
    id: int
    author: str
    kind: str
    body: str
    created_at: datetime

    @classmethod
    def of(cls, m: TicketMessage) -> MessageOut:
        return cls.model_validate(m, from_attributes=True)


class ThreadOut(BaseModel):
    ticket: TicketOut
    messages: list[MessageOut]

    @classmethod
    def of(cls, t: Thread, *, staff: bool) -> ThreadOut:
        return cls(
            ticket=TicketOut.of(t.ticket, staff=staff),
            messages=[MessageOut.of(m) for m in t.messages],
        )


def _http(e: Exception) -> HTTPException:
    if isinstance(e, LookupError):
        return HTTPException(404, "no such ticket")
    return HTTPException(422, str(e))


def build_router(
    support: Support,
    org_member: Callable[[str], Callable[..., Any]],
    session: Callable[..., Any],
) -> APIRouter:
    """Customer endpoints under ``/orgs/{org_id}/support``. Any organization member may open and
    follow tickets; the commit is left to the ``session`` dependency."""
    r = APIRouter()
    member = org_member("member")

    @r.post("/orgs/{org_id}/support/tickets", status_code=201)
    async def open_ticket(
        org_id: str,
        body: NewTicket,
        m: Any = Depends(member),
        s: AsyncSession = Depends(session),
    ) -> TicketOut:
        try:
            t = await support.open_ticket(
                s,
                org_id,
                m.user_sub,
                body.subject,
                body.body,
                priority=body.priority,
                tags=body.tags,
            )
        except ValueError as e:
            raise _http(e) from e
        return TicketOut.of(t, staff=False)

    @r.get("/orgs/{org_id}/support/tickets")
    async def mine(
        org_id: str,
        status: str | None = None,
        limit: int = Query(50, ge=1, le=200),
        m: Any = Depends(member),
        s: AsyncSession = Depends(session),
    ) -> list[TicketOut]:
        rows = await support.list_for_org(s, org_id, status=status, limit=limit)
        return [TicketOut.of(t, staff=False) for t in rows]

    @r.get("/orgs/{org_id}/support/tickets/{ticket_id}")
    async def show(
        org_id: str,
        ticket_id: str,
        m: Any = Depends(member),
        s: AsyncSession = Depends(session),
    ) -> ThreadOut:
        try:
            return ThreadOut.of(await support.thread(s, org_id, ticket_id), staff=False)
        except LookupError as e:
            raise _http(e) from e

    @r.post("/orgs/{org_id}/support/tickets/{ticket_id}/replies", status_code=201)
    async def reply(
        org_id: str,
        ticket_id: str,
        body: Reply,
        m: Any = Depends(member),
        s: AsyncSession = Depends(session),
    ) -> MessageOut:
        try:
            msg = await support.customer_reply(s, org_id, ticket_id, m.user_sub, body.body)
        except (LookupError, ValueError) as e:
            raise _http(e) from e
        return MessageOut.of(msg)

    return r


def build_staff_router(
    support: Support,
    staff: Callable[..., Any],
    session: Callable[..., Any],
) -> APIRouter:
    """The staff desk under ``/support``. ``staff`` is a dependency that returns the signed-in
    support agent (an object with ``sub``) or raises 403: use your admin console's guard."""
    r = APIRouter(prefix="/support")

    def actor(u: Any) -> Actor:
        return Actor(u.sub, "support")

    @r.get("/queue")
    async def queue(
        status: str | None = None,
        assignee: str | None = None,
        unassigned: bool = False,
        overdue: bool = False,
        limit: int = Query(100, ge=1, le=500),
        _u: Any = Depends(staff),
        s: AsyncSession = Depends(session),
    ) -> list[TicketOut]:
        rows = await support.queue(
            s,
            status=status,
            assignee=assignee,
            unassigned=unassigned,
            overdue=overdue,
            limit=limit,
        )
        return [TicketOut.of(t, staff=True) for t in rows]

    @r.get("/stats")
    async def stats(_u: Any = Depends(staff), s: AsyncSession = Depends(session)) -> dict[str, Any]:
        return await support.stats(s)

    @r.get("/tickets/{ticket_id}")
    async def show(
        ticket_id: str, _u: Any = Depends(staff), s: AsyncSession = Depends(session)
    ) -> ThreadOut:
        try:
            return ThreadOut.of(await support.staff_thread(s, ticket_id), staff=True)
        except LookupError as e:
            raise _http(e) from e

    @r.post("/tickets/{ticket_id}/replies", status_code=201)
    async def reply(
        ticket_id: str,
        body: StaffReply,
        request: Request,
        u: Any = Depends(staff),
        s: AsyncSession = Depends(session),
    ) -> MessageOut:
        try:
            msg = await support.staff_reply(
                s,
                ticket_id,
                body.body,
                actor=actor(u),
                internal=body.internal,
                status=body.status,
                request=request,
            )
        except (LookupError, ValueError) as e:
            raise _http(e) from e
        return MessageOut.of(msg)

    @r.put("/tickets/{ticket_id}/assignee")
    async def assign(
        ticket_id: str,
        body: Assign,
        request: Request,
        u: Any = Depends(staff),
        s: AsyncSession = Depends(session),
    ) -> TicketOut:
        try:
            t = await support.assign(s, ticket_id, body.assignee, actor=actor(u), request=request)
        except LookupError as e:
            raise _http(e) from e
        return TicketOut.of(t, staff=True)

    @r.patch("/tickets/{ticket_id}")
    async def change(
        ticket_id: str,
        body: Change,
        request: Request,
        u: Any = Depends(staff),
        s: AsyncSession = Depends(session),
    ) -> TicketOut:
        try:
            t = None
            if body.priority:
                t = await support.set_priority(
                    s, ticket_id, body.priority, actor=actor(u), request=request
                )
            if body.status:
                t = await support.set_status(
                    s, ticket_id, body.status, actor=actor(u), request=request
                )
            if t is None:
                t = (await support.staff_thread(s, ticket_id)).ticket
        except (LookupError, ValueError) as e:
            raise _http(e) from e
        return TicketOut.of(t, staff=True)

    return r
