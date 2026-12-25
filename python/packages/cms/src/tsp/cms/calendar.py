"""The editorial calendar: stories by date and state, who they are assigned to, and exports.

A story sits on the calendar at its scheduled time, else when it was published, else when it was
created, so drafts and ideas show up too. The assignee is kept in the item's ``attrs`` (no schema
change). CSV and ICS exports are for editors' own tools; nothing here is public.
"""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.audit import Actor, record
from tsp.db import rescope_org

from .api import Principal
from .models import Item, Version
from .service import CmsService

States = Annotated[list[str] | None, Query(max_length=10)]
MAX_ENTRIES = 1000
_CSV: dict[int | str, dict[str, Any]] = {
    200: {"content": {"text/csv": {"schema": {"type": "string"}}}}
}
_ICS: dict[int | str, dict[str, Any]] = {
    200: {"content": {"text/calendar": {"schema": {"type": "string"}}}}
}
MAX_ASSIGNEE = 100


@dataclass(frozen=True)
class CalendarEntry:
    id: uuid.UUID
    slug: str
    title: str
    type: str
    state: str
    when: datetime
    kind: Literal["planned", "published", "created"]
    assignee: str | None


def _when(item: Item) -> tuple[datetime, Literal["planned", "published", "created"]]:
    if item.state == "scheduled" and item.publish_at is not None:
        return item.publish_at, "planned"
    if item.published_at is not None:
        return item.published_at, "published"
    return item.created_at, "created"


async def calendar_entries(
    svc: CmsService,
    org_id: str,
    start: datetime,
    end: datetime,
    *,
    states: Sequence[str] = (),
    assignee: str | None = None,
    limit: int = MAX_ENTRIES,
) -> list[CalendarEntry]:
    """Stories whose calendar time is in ``[start, end)``, earliest first. ``states`` and
    ``assignee`` narrow them. Both times must be timezone-aware and ``start`` before ``end``."""
    if start.tzinfo is None or end.tzinfo is None:
        raise ValueError("the calendar needs timezone-aware times")
    if start >= end:
        raise ValueError("the calendar's start must be before its end")
    await rescope_org(svc.s, org_id)
    at = func.coalesce(
        case_planned(), Item.published_at, Item.created_at
    )  # the same rule as _when, in SQL
    where = [Item.org_id == org_id, at >= start, at < end]
    if states:
        where.append(Item.state.in_(list(states)))
    if assignee is not None:
        where.append(Item.attrs["assignee"].astext == assignee)
    rows = (
        await svc.s.execute(
            select(Item, Version.title)
            .outerjoin(Version, Version.id == Item.current_version_id)
            .where(*where)
            .order_by(at, Item.id)
            .limit(min(limit, MAX_ENTRIES))
        )
    ).all()
    out = []
    for item, title in rows:
        when, kind = _when(item)
        out.append(
            CalendarEntry(
                item.id, item.slug, title or item.slug, item.type, item.state, when, kind,
                item.attrs.get("assignee"),
            )
        )  # fmt: skip
    return out


def case_planned() -> Any:
    """``publish_at`` for a scheduled item, else NULL (so ``coalesce`` moves on)."""
    from sqlalchemy import case

    return case((Item.state == "scheduled", Item.publish_at), else_=None)


async def set_assignee(
    svc: CmsService, org_id: str, item_id: uuid.UUID, assignee: str | None, actor: Actor
) -> Item:
    """Who is responsible for the story (any short label, such as a user id or a name); ``None``
    or empty clears it. Audited as ``cms.item.assign``."""
    item = await svc.get(org_id, item_id)
    clean = (assignee or "").strip()
    if len(clean) > MAX_ASSIGNEE:
        raise ValueError(f"an assignee is at most {MAX_ASSIGNEE} characters")
    attrs = dict(item.attrs)
    if clean:
        attrs["assignee"] = clean
    else:
        attrs.pop("assignee", None)
    if attrs != item.attrs:
        item.attrs = attrs  # a new dict, so the change is noticed
        await svc.s.flush()
        await record(
            svc.s, "cms.item.assign", actor=actor, target=("cms_item", str(item.id)),
            org_id=org_id, slug=item.slug, assignee=clean or None,
        )  # fmt: skip
    return item


def _safe_cell(value: str) -> str:
    """A spreadsheet runs a cell that starts with these as a formula; quote it."""
    return "'" + value if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


def to_csv(entries: Sequence[CalendarEntry]) -> str:
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\r\n")
    w.writerow(["when", "kind", "state", "type", "slug", "title", "assignee"])
    for e in entries:
        w.writerow(
            [
                e.when.astimezone(UTC).isoformat(), e.kind, e.state, _safe_cell(e.type),
                _safe_cell(e.slug), _safe_cell(e.title), _safe_cell(e.assignee or ""),
            ]
        )  # fmt: skip
    return out.getvalue()


def _ics_text(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
        .replace("\r", "\\n")
    )


def _fold(line: str) -> list[str]:
    """Lines are at most 75 octets; a continuation starts with one space. Never splits a character."""
    parts: list[str] = []
    cur, size = "", 0
    for ch in line:
        n = len(ch.encode())
        if size + n > (75 if not parts else 74):
            parts.append(cur)
            cur, size = "", 0
        cur += ch
        size += n
    parts.append(cur)
    return [parts[0], *(" " + p for p in parts[1:])]


def to_ics(
    entries: Sequence[CalendarEntry], *, name: str = "Editorial calendar", host: str = "tsp"
) -> str:
    """An iCalendar file with one 30-minute event per story at its calendar time."""
    now = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//tsp//cms calendar//EN",
        "CALSCALE:GREGORIAN",
    ]
    lines.append(f"X-WR-CALNAME:{_ics_text(name)}")
    for e in entries:
        start = e.when.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
        detail = f"{e.state} ({e.kind})" + (f", assigned to {e.assignee}" if e.assignee else "")
        lines += [
            "BEGIN:VEVENT",
            f"UID:{e.id}@{host}",
            f"DTSTAMP:{now}",
            f"DTSTART:{start}",
            "DURATION:PT30M",
            f"SUMMARY:{_ics_text(e.title)}",
            f"DESCRIPTION:{_ics_text(detail)}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(f for line in lines for f in _fold(line)) + "\r\n"


class CalendarEntryOut(BaseModel):
    id: str
    slug: str
    title: str
    type: str
    state: str
    when: datetime
    kind: Literal["planned", "published", "created"]
    assignee: str | None


class CalendarOut(BaseModel):
    entries: list[CalendarEntryOut]


class AssigneeBody(BaseModel):
    assignee: str | None = Field(default=None, max_length=MAX_ASSIGNEE)


class AssigneeOut(BaseModel):
    assignee: str | None


def build_calendar_router(
    principal: Any,
    session: Any,
    service_factory: Any = CmsService,
) -> APIRouter:
    """Editor routes under ``/cms``: ``GET /calendar``, ``/calendar.csv`` and ``/calendar.ics``
    (``start`` and ``end`` as timezone-aware times, at most 366 days apart; ``state`` and
    ``assignee`` narrow them) and ``PUT /items/{id}/assignee``. Editors and reviewers read; editors
    assign."""
    r = APIRouter(prefix="/cms")

    def can_read(p: Principal) -> None:
        if not p.roles & {"editor", "reviewer"}:
            raise HTTPException(403, "needs the editor or reviewer role")

    async def fetch(
        p: Principal, s: AsyncSession, start: datetime, end: datetime, state: Any, assignee: Any
    ) -> list[CalendarEntry]:
        can_read(p)
        if (end - start).days > 366:
            raise HTTPException(422, "ask for at most a year at a time")
        try:
            return await calendar_entries(
                service_factory(s), p.org_id, start, end, states=state or (), assignee=assignee
            )
        except ValueError as e:
            raise HTTPException(422, str(e)) from e

    @r.get("/calendar")
    async def calendar(
        start: datetime,
        end: datetime,
        state: States = None,
        assignee: Annotated[str | None, Query(max_length=MAX_ASSIGNEE)] = None,
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> CalendarOut:
        rows = await fetch(p, s, start, end, state, assignee)
        return CalendarOut(
            entries=[CalendarEntryOut(**{**e.__dict__, "id": str(e.id)}) for e in rows]
        )

    @r.get("/calendar.csv", response_class=Response, responses=_CSV)
    async def calendar_csv(
        start: datetime,
        end: datetime,
        state: States = None,
        assignee: Annotated[str | None, Query(max_length=MAX_ASSIGNEE)] = None,
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> Response:
        rows = await fetch(p, s, start, end, state, assignee)
        return Response(
            to_csv(rows),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="calendar.csv"'},
        )

    @r.get("/calendar.ics", response_class=Response, responses=_ICS)
    async def calendar_ics(
        start: datetime,
        end: datetime,
        state: States = None,
        assignee: Annotated[str | None, Query(max_length=MAX_ASSIGNEE)] = None,
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> Response:
        rows = await fetch(p, s, start, end, state, assignee)
        return Response(
            to_ics(rows),
            media_type="text/calendar; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="calendar.ics"'},
        )

    @r.put("/items/{item_id}/assignee")
    async def assign(
        item_id: uuid.UUID,
        body: AssigneeBody,
        p: Principal = Depends(principal),
        s: AsyncSession = Depends(session),
    ) -> AssigneeOut:
        if "editor" not in p.roles:
            raise HTTPException(403, "needs the editor role")
        try:
            item = await set_assignee(
                service_factory(s), p.org_id, item_id, body.assignee, Actor(p.sub, "editor")
            )
        except LookupError as e:
            raise HTTPException(404, str(e)) from e
        return AssigneeOut(assignee=item.attrs.get("assignee"))

    return r
