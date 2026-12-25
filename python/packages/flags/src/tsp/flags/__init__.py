"""Feature flags and kill switches."""

from pathlib import Path

from .api import build_router, require_enabled, require_not_killed
from .models import Flag, FlagExposure, FlagSchedule
from .service import (
    FlagChange,
    FlagContext,
    Flags,
    FlagUpdate,
    apply_due,
    bucket,
    cancel_scheduled,
    history,
    pending_schedules,
    register_scheduled_flips,
    schedule_change,
)

__all__ = [
    "Flag",
    "FlagChange",
    "FlagSchedule",
    "apply_due",
    "cancel_scheduled",
    "history",
    "pending_schedules",
    "register_scheduled_flips",
    "schedule_change",
    "FlagExposure",
    "FlagContext",
    "FlagUpdate",
    "Flags",
    "bucket",
    "build_router",
    "migrations_path",
    "require_enabled",
    "require_not_killed",
]


def migrations_path() -> Path:
    """Alembic version folder; pass this module to ``tsp.db.upgrade(modules=["tsp.flags"])``."""
    return Path(__file__).parent / "migrations" / "versions"
