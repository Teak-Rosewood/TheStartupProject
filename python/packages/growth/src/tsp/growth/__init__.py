"""Waitlist, first-party events, attribution, referrals, in-app feedback and business metrics."""

from pathlib import Path

from . import events, experiments, feedback, metrics, referrals
from .leads import Captcha, Leads
from .models import Event, Feedback, Lead, Referral, ReferralCode

__all__ = [
    "Captcha",
    "Event",
    "Feedback",
    "Lead",
    "Leads",
    "Referral",
    "ReferralCode",
    "events",
    "experiments",
    "feedback",
    "metrics",
    "migrations_path",
    "referrals",
]


def migrations_path() -> Path:
    """Alembic version folder; pass this module to ``tsp.db.upgrade(modules=["tsp.growth"])``."""
    return Path(__file__).parent / "migrations" / "versions"
