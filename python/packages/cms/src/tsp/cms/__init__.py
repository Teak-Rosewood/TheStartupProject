"""Editorial backend: versions, language variants, review states, publish checks, scheduling."""

from pathlib import Path

from .api import (
    Principal,
    PublicMonths,
    PublicStory,
    PublicStoryList,
    PublicStoryPage,
    PublicStorySummary,
    PublicTopics,
    ServedStory,
    StoryAccess,
    StoryCheck,
    build_public_router,
    build_router,
    reading_seconds,
)
from .bulk import Bulk, Doc, parse_json, parse_markdown, to_markdown
from .bulk_api import build_bulk_router
from .calendar import (
    CalendarEntry,
    build_calendar_router,
    calendar_entries,
    set_assignee,
    to_csv,
    to_ics,
)
from .checks import (
    AiImagesLabelled,
    AllVariantsReady,
    CheckRegistry,
    CheckResult,
    DisclosurePresent,
    PublishCheck,
    RequiredFields,
    default_registry,
)
from .complaints import ComplaintsConfig, ComplaintsDesk, Level
from .complaints_api import build_complaints_router, build_intake_router
from .compliance import register_complaints_with_compliance
from .embargo import is_embargoed, not_embargoed
from .jobs import register_jobs
from .lifecycle import LifecycleConfig, is_refreshable
from .links import LinkChecker, extract_links, http_fetcher
from .links_api import build_links_router
from .models import (
    CheckResultRow,
    Complaint,
    ComplaintEvent,
    Correction,
    DisclosureTemplate,
    Item,
    LinkCheck,


    RelatedPin,
    Review,
    Series,
    SeriesItem,
    Variant,
    Version,
    Window,
)
from .related import Related, RelatedError, Suggestion
from .related_api import build_related_router
from .service import CmsError, CmsService, Diff, PublishBlocked, Translator
from .templates import BlockSpec, StoryTemplate, Templates, load_templates
from .tm import TranslationMemory
from .tm import missing_terms as missing_glossary_terms
from .windows import WindowExists, WindowRules, Windows, flag_key, sync_window_flags

__all__ = [
    "TranslationMemory",
    "missing_glossary_terms",
    "BlockSpec",
    "StoryTemplate",
    "Templates",
    "load_templates",


from .webhooks import STORY_EVENTS, story_event, story_hook, story_payload
from .windows import WindowExists, WindowRules, Windows, flag_key, sync_window_flags

__all__ = [
    "STORY_EVENTS",
    "story_event",
    "story_hook",
    "story_payload",


    "LinkCheck",
    "LinkChecker",
    "build_links_router",
    "extract_links",
    "http_fetcher",


    "Related",
    "RelatedError",
    "RelatedPin",
    "Suggestion",
    "build_related_router",
    "AiImagesLabelled",
    "Bulk",
    "Doc",
    "build_bulk_router",
    "parse_json",
    "parse_markdown",
    "to_markdown",
    "AllVariantsReady",
    "CheckRegistry",
    "CheckResult",
    "CheckResultRow",
    "CmsError",
    "CalendarEntry",
    "CmsService",
    "Series",
    "SeriesItem",
    "build_calendar_router",
    "calendar_entries",
    "set_assignee",
    "to_csv",
    "to_ics",
    "is_embargoed",
    "not_embargoed",
    "Translator",
    "Complaint",
    "ComplaintEvent",
    "ComplaintsConfig",
    "ComplaintsDesk",
    "Correction",
    "Diff",
    "DisclosurePresent",
    "DisclosureTemplate",
    "Item",
    "Level",
    "LifecycleConfig",
    "Principal",
    "PublicMonths",
    "PublicStory",
    "PublicStoryList",
    "PublicStoryPage",
    "PublicStorySummary",
    "PublicTopics",
    "PublishBlocked",
    "PublishCheck",
    "Review",
    "ServedStory",
    "StoryAccess",
    "StoryCheck",
    "Window",
    "WindowRules",
    "WindowExists",
    "Windows",
    "RequiredFields",
    "Variant",
    "Version",
    "build_complaints_router",
    "build_intake_router",
    "build_public_router",
    "build_router",
    "is_refreshable",
    "default_registry",
    "flag_key",
    "migrations_path",
    "reading_seconds",
    "register_complaints_with_compliance",
    "register_jobs",
    "sync_window_flags",
    "templates_dir",
]


def templates_dir() -> Path:
    """Pass this to ``Templates(...)`` so the notifier can render the complaint and review emails."""
    return Path(__file__).parent / "templates"


def migrations_path() -> Path:
    """Alembic version folder; pass this module to ``tsp.db.upgrade(modules=["tsp.cms"])``."""
    return Path(__file__).parent / "migrations" / "versions"
