"""Usage records and credit pricing for metered features."""

from pathlib import Path

from .api import build_router
from .models import UsageBudget, UsageRecord
from .service import (
    Rates,
    RateTable,
    estimate_tokens,
    price_credits,
    rates_for,
    record_usage,
    summary,
    usage_count,
)
from .statements import (
    check_all_budgets,
    check_budget,
    set_budget,
    statement,
    statement_csv,
)

__all__ = [
    "RateTable",
    "Rates",
    "UsageBudget",
    "UsageRecord",
    "build_router",
    "check_all_budgets",
    "check_budget",
    "estimate_tokens",
    "migrations_path",
    "price_credits",
    "rates_for",
    "record_usage",
    "set_budget",
    "statement",
    "statement_csv",
    "summary",
    "usage_count",
]


def migrations_path() -> Path:
    """Alembic version folder; pass this module to ``tsp.db.upgrade(modules=["tsp.metering"])``."""
    return Path(__file__).parent / "migrations" / "versions"
