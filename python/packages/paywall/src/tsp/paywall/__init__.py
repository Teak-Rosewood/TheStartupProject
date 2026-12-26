"""Metered and hard paywalls."""

from pathlib import Path

from .api import build_router, visitor_from_request
from .compliance import register_with_compliance
from .crawlers import Resolver, SystemResolver, paywall_jsonld, verify_crawler
from .jobs import register_jobs
from .meter import COOKIE, device_key, new_meter_id, sign, verify
from .models import Credit, Gift, Policy, Read, Unlock
from .service import Decision, Entitled, GiftHook, InsufficientCredits, Item, Paywall, Visitor


from .models import Credit, Gift, OfferGrant, Policy, Read, Unlock
from .offers import Eligibility, OfferError, OfferRule, Offers, Standing, load_offers
from .service import Decision, Entitled, InsufficientCredits, Item, Paywall, Visitor

__all__ = [
    "COOKIE",
    "GiftHook",
    "Credit",
    "Decision",
    "Eligibility",
    "Entitled",
    "Gift",
    "InsufficientCredits",
    "Item",
    "OfferError",
    "OfferGrant",
    "OfferRule",
    "Offers",
    "Paywall",
    "Policy",
    "Read",
    "Resolver",
    "Standing",
    "SystemResolver",
    "Unlock",
    "Visitor",
    "build_router",
    "device_key",
    "load_offers",
    "migrations_path",
    "new_meter_id",
    "paywall_jsonld",
    "register_jobs",
    "register_with_compliance",
    "sign",
    "verify",
    "verify_crawler",
    "visitor_from_request",
]


def migrations_path() -> Path:
    """Alembic version folder; pass this module to ``tsp.db.upgrade(modules=["tsp.paywall"])``."""
    return Path(__file__).parent / "migrations" / "versions"
