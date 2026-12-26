"""Reader engagement: polls, read receipts, streaks, points, badges, onboarding."""

from pathlib import Path

from .api import build_public_router, build_router, build_staff_router, build_submissions_router
from .compliance import register_with_compliance
from .config import BadgeRule, EngageConfig, ReadPolicy
from .jobs import purge_rejected, register_jobs, snapshot_polls


from .jobs import purge_rejected, register_jobs
from .models import (
    Badge,
    OnboardingStep,
    Point,
    Poll,
    PollSnapshot,
    Reaction,
    Receipt,


    Receipt,
    Reply,
    Response,
    Streak,
    Submission,
)
from .moderation import (
    Blocklist,
    Draft,
    FactCheckHook,
    Length,
    LlmRubric,
    Moderator,
    Verdict,
    build_workflow,
    default_moderators,
    push_prompts,
)
from .notices import (
    Decided,
    TakeNotice,
    all_notices,
    email_notices,
    inapp_notices,
    push_notices,
    take_notice,
)
from .onboarding import Onboarding
from .points import Points
from .polls import PollError, Polls
from .reactions import ReactionError, Reactions, TooManyReactions
from .reactions_api import build_reactions_router
from .receipts import Receipts, TooManyPings
from .replies import Replies, ReplyError
from .replies_api import build_replies_router
from .service import Engage, ReadOutcome
from .streaks import Streaks, StreakState, previous_week_key, week_key
from .submissions import APPEAL_CATEGORY, Eligibility, SubmissionError, Submissions

__all__ = [
    "build_reactions_router",
    "Reaction",
    "ReactionError",
    "Reactions",
    "TooManyReactions",


    "Replies",
    "Reply",
    "ReplyError",
    "build_replies_router",
    "APPEAL_CATEGORY",
    "Badge",
    "Decided",
    "TakeNotice",
    "all_notices",
    "email_notices",
    "inapp_notices",
    "push_notices",
    "templates_dir",
    "take_notice",
    "Blocklist",
    "Draft",
    "Eligibility",
    "FactCheckHook",
    "Length",
    "LlmRubric",
    "Moderator",
    "Submission",
    "build_public_router",
    "build_staff_router",
    "SubmissionError",
    "Submissions",
    "Verdict",
    "build_submissions_router",
    "build_workflow",
    "default_moderators",
    "push_prompts",
    "BadgeRule",
    "Engage",
    "EngageConfig",
    "Onboarding",
    "OnboardingStep",
    "Point",
    "Points",
    "Poll",
    "PollError",
    "Polls",
    "ReadOutcome",
    "ReadPolicy",
    "Receipt",
    "Receipts",
    "Response",
    "Streak",
    "StreakState",
    "Streaks",
    "TooManyPings",
    "PollSnapshot",
    "build_router",
    "migrations_path",
    "previous_week_key",
    "purge_rejected",
    "register_jobs",
    "snapshot_polls",
    "register_with_compliance",
    "week_key",
]


def templates_dir() -> Path:
    """Pass this to ``tsp.notify.Templates(...)`` so the notifier can render the take emails."""
    return Path(__file__).parent / "templates"


def migrations_path() -> Path:
    """Alembic version folder; pass this module to ``tsp.db.upgrade(modules=["tsp.engage"])``."""
    return Path(__file__).parent / "migrations" / "versions"
