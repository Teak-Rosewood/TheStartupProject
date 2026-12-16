from __future__ import annotations

import logging
from typing import Any

from .service import Uploads

log = logging.getLogger("tsp.storage")

SWEEP = "storage.sweep_abandoned"


def register_jobs(registry: Any, uploads: Uploads, *, every: str = "every 1h") -> None:
    """Register the hourly sweep that frees the quota of uploads nobody completed."""

    @registry.job(SWEEP)
    async def sweep(ctx: Any, payload: dict[str, Any]) -> None:
        n = await uploads.sweep_abandoned(ctx.session)
        if n:
            log.info("marked %s abandoned uploads", n)

    registry.schedule("storage-sweep", every, SWEEP)
