"""Customer support desk."""

from pathlib import Path

from .api import build_router, build_staff_router
from .models import PRIORITIES, STATUSES, Ticket, TicketMessage
from .service import DEFAULT_TARGETS, Policy, Support, Thread

__all__ = [
    "DEFAULT_TARGETS",
    "PRIORITIES",
    "STATUSES",
    "Policy",
    "Support",
    "Thread",
    "Ticket",
    "TicketMessage",
    "build_router",
    "build_staff_router",
    "migrations_path",
]


def migrations_path() -> Path:
    """Alembic version folder; pass this module to ``tsp.db.upgrade(modules=["tsp.support"])``."""
    return Path(__file__).parent / "migrations" / "versions"
