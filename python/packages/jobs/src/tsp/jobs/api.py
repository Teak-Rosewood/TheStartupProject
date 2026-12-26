from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.audit import Actor

from . import dead


class DeadJobOut(BaseModel):
    id: int
    name: str
    queue: str
    attempts: int
    last_error: str | None
    created_at: datetime
    died_at: datetime | None
    payload: dict[str, Any]


class RetryBody(BaseModel):
    ids: list[int] | None = None
    name: str | None = None
    queue: str | None = None


def build_admin_router(staff: Callable[..., Any], session: Callable[..., Any]) -> APIRouter:
    """Staff endpoints under ``/jobs``. ``staff`` is a dependency returning the signed-in staff member
    (an object with ``sub``) or raising 403; mount it on your admin API, not the public one."""
    r = APIRouter(prefix="/jobs")

    @r.get("/dead")
    async def list_dead(
        name: str | None = None,
        queue: str | None = None,
        before_id: int | None = None,
        limit: int = Query(50, ge=1, le=500),
        _u: Any = Depends(staff),
        s: AsyncSession = Depends(session),
    ) -> list[DeadJobOut]:
        rows = await dead.list_dead(s, name=name, queue=queue, before_id=before_id, limit=limit)
        return [DeadJobOut(**vars(j)) for j in rows]

    @r.get("/dead/summary")
    async def summary(
        _u: Any = Depends(staff), s: AsyncSession = Depends(session)
    ) -> list[dict[str, Any]]:
        return await dead.dead_summary(s)

    @r.post("/dead/retry")
    async def retry(
        body: RetryBody,
        request: Request,
        u: Any = Depends(staff),
        s: AsyncSession = Depends(session),
    ) -> dict[str, int]:
        try:
            n = await dead.retry_dead(
                s,
                actor=Actor(u.sub, "staff"),
                ids=body.ids,
                name=body.name,
                queue=body.queue,
                request=request,
            )
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        return {"retried": n}

    @r.delete("/dead")
    async def purge(
        request: Request,
        older_than_days: float = Query(..., ge=0),
        name: str | None = None,
        queue: str | None = None,
        u: Any = Depends(staff),
        s: AsyncSession = Depends(session),
    ) -> dict[str, int]:
        n = await dead.purge_dead(
            s,
            actor=Actor(u.sub, "staff"),
            older_than=timedelta(days=older_than_days),
            name=name,
            queue=queue,
            request=request,
        )
        return {"purged": n}

    return r
