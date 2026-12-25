"""External data sources and connectors: strategy fallback, cursors, health checks."""

from pathlib import Path

from .api import build_router
from .checks import CheckResult, SourceChecks
from .config import SourcesConfig
from .connector import (
    Connector,
    ConnectorContext,
    Item,
    PageUnavailable,
    PaidBudget,
    SourceInfo,
    Strategy,
    StrategyFailed,
)
from .health import SourceHealth, source_health
from .jobs import register_jobs
from .models import Check, Cursor, Run, Source
from .registry import connectors, get_connector, register_connector
from .rewind import RewindError, RewindPlan, replay, rewind_cursor
from .runner import ReconcileReport, RunResult, SourceDisabled, SourceRunner, StreamResult
from .seed import SeedContext, SeedItem, SeedStep, SeedSummary, run_step, verify_counts
from .store import LocalRawStore, RawStore, S3RawStore
from .strategies import (
    ApiPage,
    BulkFileStrategy,
    Entry,
    HttpListStrategy,
    JsonApiStrategy,
    Listing,
    PaidApiStrategy,
    SitemapStrategy,
)
from .tabular import TabularStrategy, row_cursor

__all__ = [
    "RewindError",
    "RewindPlan",
    "replay",
    "rewind_cursor",
    "ApiPage",
    "BulkFileStrategy",
    "TabularStrategy",
    "row_cursor",
    "Check",
    "CheckResult",
    "Connector",
    "ConnectorContext",
    "Cursor",
    "Entry",
    "HttpListStrategy",
    "Item",
    "JsonApiStrategy",
    "Listing",
    "LocalRawStore",
    "PaidApiStrategy",
    "PaidBudget",
    "RawStore",
    "ReconcileReport",
    "Run",
    "RunResult",
    "S3RawStore",
    "SitemapStrategy",
    "Source",
    "SeedContext",
    "SeedItem",
    "SeedStep",
    "SeedSummary",
    "SourceChecks",
    "SourceHealth",
    "source_health",


    "run_step",
    "verify_counts",
    "SourceDisabled",
    "SourceInfo",
    "SourceRunner",
    "SourcesConfig",
    "Strategy",
    "PageUnavailable",
    "StrategyFailed",
    "StreamResult",
    "build_router",
    "connectors",
    "get_connector",
    "migrations_path",
    "register_connector",
    "register_jobs",
]


def migrations_path() -> Path:
    """Alembic version folder; pass this module to ``tsp.db.upgrade(modules=["tsp.sources"])``."""
    return Path(__file__).parent / "migrations" / "versions"
