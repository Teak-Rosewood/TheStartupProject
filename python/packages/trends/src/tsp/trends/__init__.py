"""Interest signals for topics, scored daily into a candidate list for an editor."""

from pathlib import Path

from .api import build_router
from .jobs import register_jobs
from .models import CandidateRow, SignalRow, TopicChange, TopicRow
from .report import Movement, Picked, Trending, WeeklyReport, week_of, weekly_report
from .scorer import Point, Scored, combine, daily_value, dedupe, series_z, zscore
from .service import Conflict, NotFound, TrendsConfig, TrendsError, TrendsService


from .models import CandidateRow, SignalRow, TopicRow
from .scorer import (
    Contribution,
    Explanation,
    Point,
    Scored,
    combine,
    daily_value,
    dedupe,
    explain,
    series_z,
    weight_for,
    zscore,
)
from .service import (
    Conflict,
    NotFound,
    TrendsConfig,
    TrendsError,
    TrendsService,
    config_from_dict,
)
from .signals import (
    CustomFeedSignal,
    EmergingTermsSignal,
    FeedVolumeSignal,
    GdeltVolumeSignal,
    SearchTrendsSignal,
    Signal,
    SignalPoint,
    SignalUnavailable,
    Topic,
    TrendsContext,
    gdelt_query,
    parse_feed,
    scrape_rung,
)

__all__ = [
    "Movement",
    "Picked",
    "Trending",
    "WeeklyReport",
    "week_of",
    "weekly_report",
    "CandidateRow",
    "Conflict",
    "Contribution",
    "Explanation",
    "CustomFeedSignal",
    "EmergingTermsSignal",
    "FeedVolumeSignal",
    "GdeltVolumeSignal",
    "gdelt_query",
    "NotFound",
    "Point",
    "Scored",
    "SearchTrendsSignal",
    "Signal",
    "SignalPoint",
    "SignalRow",
    "SignalUnavailable",
    "Topic",
    "TopicChange",
    "TopicRow",
    "TrendsConfig",
    "TrendsContext",
    "TrendsError",
    "TrendsService",
    "build_router",
    "combine",
    "config_from_dict",
    "explain",
    "weight_for",
    "daily_value",
    "dedupe",
    "migrations_path",
    "parse_feed",
    "register_jobs",
    "scrape_rung",
    "series_z",
    "zscore",
]


def migrations_path() -> Path:
    """Alembic version folder; pass this module to ``tsp.db.upgrade(modules=["tsp.trends"])``."""
    return Path(__file__).parent / "migrations" / "versions"
