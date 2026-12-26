from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import FlagExposure


def register_with_compliance(compliance: Any) -> None:
    """Include a person's rollout exposures (when the flag subject is their user id) in their data
    export, and remove them when the account is deleted."""

    async def export(session: AsyncSession, sub: str) -> dict[str, Any]:
        rows = (
            await session.execute(
                select(FlagExposure)
                .where(FlagExposure.subject == sub)
                .order_by(FlagExposure.flag_key)
            )
        ).scalars()
        return {
            "flag_exposures": [
                {"flag": r.flag_key, "enabled": r.enabled, "first_at": r.first_at, "hits": r.hits}
                for r in rows
            ]
        }

    async def erase(session: AsyncSession, sub: str) -> None:
        await session.execute(delete(FlagExposure).where(FlagExposure.subject == sub))

    compliance.register_exporter("flags", export)
    compliance.register_eraser("flags", erase)
