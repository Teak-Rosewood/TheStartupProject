from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from .models import AuditLog


@dataclass(frozen=True)
class Actor:
    """Who acted. ``role`` is free text such as ``user``, ``support``, ``system``."""

    sub: str | None
    role: str = "user"


@dataclass(frozen=True)
class AuditEntry:
    action: str
    actor: Actor
    target_type: str | None = None
    target_id: str | None = None
    ip: str | None = None
    request_id: str | None = None
    meta: dict[str, Any] | None = None


def client_ip(request: Any, *, hops: int | None = None) -> str | None:
    """The viewer's IP address.

    Each proxy appends the address it received the request from to ``X-Forwarded-For``, so only
    the entry ``hops`` from the right was added by our own edge; anything left of it came from the
    client and can say anything. ``hops`` defaults to ``TSP_TRUSTED_PROXY_HOPS`` (1: CloudFront
    straight to the task). With 0, or no header, the connection's peer address is used.
    """
    if hops is None:
        hops = int(os.environ.get("TSP_TRUSTED_PROXY_HOPS") or 1)
    xff = request.headers.get("x-forwarded-for")
    if xff and hops > 0:
        entries = [e.strip() for e in str(xff).split(",") if e.strip()]
        if entries:
            return entries[-hops] if len(entries) >= hops else entries[0]
    return request.client.host if request.client else None


async def record(
    session: AsyncSession,
    action: str,
    *,
    actor: Actor,
    target: tuple[str, str] | None = None,
    request: Any = None,
    **meta: Any,
) -> None:
    """Add an audit row in the caller's transaction, so it commits or rolls back with the change."""
    session.add(
        AuditLog(
            actor_sub=actor.sub,
            actor_role=actor.role,
            action=action,
            target_type=target[0] if target else None,
            target_id=target[1] if target else None,
            ip=client_ip(request) if request is not None else None,
            request_id=getattr(request.state, "request_id", None) if request is not None else None,
            meta=meta,
        )
    )
    await session.flush()
