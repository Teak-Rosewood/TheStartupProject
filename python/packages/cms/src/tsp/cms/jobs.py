from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from tsp.jobs import JobContext, JobRegistry

from .complaints import ComplaintsDesk
from .links import Fetcher, LinkChecker
from .service import CmsService, Translator
from .windows import sync_window_flags

PUBLISH_DUE = "cms.publish_due"
LIFECYCLE = "cms.lifecycle"
COMPLAINTS_SLA = "cms.complaints_sla"
WINDOWS_SYNC = "cms.windows_sync"
TRANSLATE_MISSING = "cms.translate_missing"
CHECK_LINKS = "cms.check_links"


def register_jobs(
    registry: JobRegistry,
    *,
    flags: Any = None,
    desk: Callable[[AsyncSession], ComplaintsDesk] | None = None,
    translate: Translator | None = None,
    translate_languages: Sequence[str] = (),
    translate_limit: int = 10,
    link_fetcher: Fetcher | None = None,
    site_url: str = "",
    link_limit: int = 50,
    link_max_fetches: int = 200,
    **service_kwargs: Any,
) -> None:
    """``cms.publish_due`` every minute: publish scheduled items that are due. ``cms.lifecycle`` daily:
    review reminders and automatic freezing. With ``desk``, ``cms.complaints_sla`` hourly: warn before
    and escalate after complaint deadlines. With ``flags``, ``cms.windows_sync`` every minute: keep the
    ``cms.window.<name>`` flags in step with the restricted-mode windows. With ``translate`` and
    ``translate_languages``, ``cms.translate_missing`` every 15 minutes: draft up to
    ``translate_limit`` missing languages (``CmsService.translate_missing``). With ``link_fetcher``,
    ``cms.check_links`` daily: check the links of the stalest published stories (``tsp.cms.links``)."""

    @registry.job(PUBLISH_DUE)
    async def publish_due(ctx: JobContext, payload: dict[str, Any]) -> None:
        await CmsService(ctx.session, **service_kwargs).publish_due()

    registry.schedule("cms-publish-due", "every 1m", PUBLISH_DUE)

    @registry.job(LIFECYCLE)
    async def lifecycle(ctx: JobContext, payload: dict[str, Any]) -> None:
        await CmsService(ctx.session, **service_kwargs).run_lifecycle()

    registry.schedule("cms-lifecycle", "daily 05:20", LIFECYCLE)

    if desk is not None:

        @registry.job(COMPLAINTS_SLA)
        async def complaints_sla(ctx: JobContext, payload: dict[str, Any]) -> None:
            await desk(ctx.session).run_sla()

        registry.schedule("cms-complaints-sla", "every 1h", COMPLAINTS_SLA)

    if flags is not None:
        clock = service_kwargs.get("clock")

        @registry.job(WINDOWS_SYNC)
        async def windows_sync(ctx: JobContext, payload: dict[str, Any]) -> None:
            await sync_window_flags(ctx.session, flags, **({"clock": clock} if clock else {}))

        registry.schedule("cms-windows-sync", "every 1m", WINDOWS_SYNC)

    if translate is not None and translate_languages:
        languages = tuple(translate_languages)

        @registry.job(TRANSLATE_MISSING)
        async def translate_missing(ctx: JobContext, payload: dict[str, Any]) -> None:
            await CmsService(ctx.session, **service_kwargs).translate_missing(
                languages, translate, limit=translate_limit
            )

        registry.schedule("cms-translate-missing", "every 15m", TRANSLATE_MISSING)

    if link_fetcher is not None:
        fetcher = link_fetcher

        @registry.job(CHECK_LINKS)
        async def check_links(ctx: JobContext, payload: dict[str, Any]) -> None:
            checker = LinkChecker(ctx.session, fetcher, site_url=site_url)
            await checker.run(limit=link_limit, max_fetches=link_max_fetches)

        registry.schedule("cms-check-links", "daily 04:40", CHECK_LINKS)
