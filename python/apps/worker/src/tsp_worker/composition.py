"""Put the libraries together and give each one its schedule.

``build(settings, db, ...)`` makes the services; ``register(registry, parts)`` adds their jobs to a
``JobRegistry``. A product with its own worker calls ``register`` on its registry; the standalone
``tsp-worker run`` uses ``build_registry``, which also adds email delivery.

| Job | When (UTC) | Does |
|---|---|---|
| ``sources.dispatch`` | every 5 min | queues ``sources.sync`` for each enabled source whose schedule is due |
| ``sources.check`` / ``sources.reconcile`` | daily 03:00 / 04:00 | robots.txt and terms checks; strategy comparison on Mondays |
| ``graph.ingest`` | every 15 min | new and changed source items into the knowledge graph |
| ``trends.collect`` | every hour | every signal, every organization with topics |
| ``trends.scan`` | daily 05:00 | yesterday's candidate list; new scores also go to graph series |
| ``trends.prune`` | daily 06:00 | signal points older than 60 days |
| ``trends.weekly_report`` | daily 06:30, builds on Mondays | last week's "what moved" report to ``reports/trends/<org>/<week>.json`` and ``.md`` |
| ``distribute.site`` | every hour | robots.txt and sitemaps from published CMS items |
| ``distribute.cards`` | every hour | share cards for published items |
| ``distribute.digest`` | daily 07:00, sends on ``DIGEST_WEEKDAY`` | weekly newsletter to opted-in addresses |
| ``i18n.report`` | daily 04:30 | missing translations: interface strings and published items |
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tsp.cache import Cache, NullCache, cache_from_url
from tsp.crawl import HttpFetcher
from tsp.db import Database
from tsp.distribute import templates_dir
from tsp.i18n import Catalog
from tsp.jobs import JobContext, JobRegistry
from tsp.notify import Notifier, Outgoing, SesTransport, Templates
from tsp.notify import register_jobs as register_notify_jobs
from tsp.sources import LocalRawStore, RawStore, S3RawStore, SourceChecks, SourceRunner
from tsp.sources import register_jobs as register_source_jobs
from tsp.storage import LocalObjectStore, S3ObjectStore
from tsp.trends import (
    CustomFeedSignal,
    EmergingTermsSignal,
    FeedVolumeSignal,
    GdeltVolumeSignal,
    Signal,
    TrendsService,
)
from tsp.trends import register_jobs as register_trend_jobs

from . import connectors  # noqa: F401  (registers the sample connector)
from .knowledge import ingest_source_items, trend_score_recorder
from .settings import Settings
from .site import SiteJobs

log = logging.getLogger("tsp_worker")


@dataclass
class Parts:
    settings: Settings
    db: Database
    runner: SourceRunner
    checks: SourceChecks
    trends: TrendsService
    site: SiteJobs
    notifier: Notifier


class LogTransport:
    """Development stand-in for SES: logs what would be sent."""

    async def send(self, mail: Outgoing) -> str:
        log.info("email to=%s subject=%r category=%s", mail.to, mail.message.subject, mail.category)
        return "dev-" + mail.to


def build_notifier(settings: Settings, env: dict[str, str] | None = None) -> Notifier:
    """SES when ``SES_FROM`` is set, otherwise a transport that only logs. Uses the same variables as
    the sample API, so both send as the same product."""
    e = dict(os.environ) if env is None else env
    if e.get("SES_FROM") and not e.get("NOTIFY_SECRET"):
        # The development value is public: links signed with it could be forged for any address.
        raise ValueError("set NOTIFY_SECRET: SES_FROM sends real mail with signed links")
    transport = (
        SesTransport(
            e.get("AWS_REGION"),
            e.get("SES_CONFIG_SET_TRANSACTIONAL"),
            e.get("SES_CONFIG_SET_MARKETING"),
        )
        if e.get("SES_FROM")
        else LogTransport()
    )
    return Notifier(
        transport,
        Templates(templates_dir()),
        sender=e.get("SES_FROM", "dev <no-reply@localhost>"),
        brand=e.get("BRAND_NAME", settings.site_name),
        base_url=e.get("APP_URL", settings.site_url),
        secret=e.get("NOTIFY_SECRET") or "dev-only-notify-secret-change-me-0123456789",
        footer=e.get("EMAIL_FOOTER", ""),
    )


def signals(settings: Settings) -> dict[str, Signal]:
    """What trends listens to. The source items need no network; feeds and GDELT are opt-in."""
    out: dict[str, Signal] = {}
    for key in settings.source_keys:
        sig = CustomFeedSignal(key, settings.source_stream)
        out[sig.name] = sig
    if settings.trend_feeds:
        out["feed_volume"] = FeedVolumeSignal(settings.trend_feeds)
        out["emerging_terms"] = EmergingTermsSignal(settings.trend_feeds)
    if settings.gdelt:
        out["gdelt_volume"] = GdeltVolumeSignal()
    return out


def build(
    settings: Settings,
    db: Database,
    *,
    http: HttpFetcher | None = None,
    cache: Cache | None = None,
    raw_store: RawStore | None = None,
    store: Any = None,
    notifier: Notifier | None = None,
    catalog: Catalog | None = None,
    secrets: dict[str, str] | None = None,
) -> Parts:
    """Make every service the jobs use. Anything not passed is built from ``settings``."""
    data = Path(settings.data_dir)
    http = http or HttpFetcher()
    cache = cache or (cache_from_url(settings.cache_url) if settings.cache_url else NullCache())
    raw_store = raw_store or (
        S3RawStore(settings.sources_bucket)
        if settings.sources_bucket
        else LocalRawStore(data / "sources")
    )
    store = store or (
        S3ObjectStore(settings.bucket) if settings.bucket else LocalObjectStore(data / "files")
    )
    notifier = notifier or build_notifier(settings)
    catalog = catalog or Catalog(*settings.i18n_dirs, default=settings.default_lang)
    secrets = secrets if secrets is not None else _secrets()
    return Parts(
        settings=settings,
        db=db,
        runner=SourceRunner(db, raw_store, cache, http, config=secrets),
        checks=SourceChecks(db, http, cache),
        trends=TrendsService(
            db, http, signals(settings), notify=trend_score_recorder(db), secrets=secrets
        ),
        site=SiteJobs(settings, store, catalog, notifier),
        notifier=notifier,
    )


def _secrets() -> dict[str, str]:
    """``TSP_SOURCES_SECRET_RECIPES_API_KEY`` becomes ``recipes_api_key``, as in ``tsp-sources``."""
    prefix = "TSP_SOURCES_SECRET_"
    return {k[len(prefix) :].lower(): v for k, v in os.environ.items() if k.startswith(prefix)}


def register(registry: JobRegistry, parts: Parts) -> None:
    """Add the sources, trends, graph, distribute and i18n jobs and their schedules to ``registry``."""
    s = parts.settings
    register_source_jobs(registry, parts.runner, parts.checks)

    async def write_trend_report(org_id: str, report: Any) -> None:
        week = report.week_start.isoformat()
        base = f"reports/trends/{org_id}/{week}"
        await parts.site.store.write(
            base + ".json",
            json.dumps(report.to_json(), ensure_ascii=False, indent=2).encode(),
            "application/json",
        )
        await parts.site.store.write(base + ".md", report.to_markdown().encode(), "text/markdown")

    register_trend_jobs(registry, parts.trends, report_sink=write_trend_report)

    @registry.job("graph.ingest")
    async def graph_ingest(ctx: JobContext, payload: dict[str, Any]) -> None:
        r = await ingest_source_items(ctx.session, s.org_id, s.source_keys)
        if r.new or r.updated:
            log.info("graph ingest: %d new, %d updated", r.new, r.updated)

    @registry.job("distribute.site")
    async def site_files(ctx: JobContext, payload: dict[str, Any]) -> None:
        await parts.site.publish_files(ctx.session)

    @registry.job("distribute.cards")
    async def cards(ctx: JobContext, payload: dict[str, Any]) -> None:
        run = await parts.site.render_cards(ctx.session, limit=int(payload.get("limit", 200)))
        if run.rendered or run.failed:
            log.info("share cards: %d new, %d failed", run.rendered, len(run.failed))

    @registry.job("distribute.digest")
    async def digest(ctx: JobContext, payload: dict[str, Any]) -> None:
        if datetime.now(UTC).weekday() != s.digest_weekday and not payload.get("force"):
            return  # scheduled daily, sends once a week
        counts = await parts.site.send_weekly_digest(ctx.session)
        log.info("weekly digest queued: %s", counts or "nothing published this week")

    @registry.job("i18n.report")
    async def i18n_report(ctx: JobContext, payload: dict[str, Any]) -> None:
        await parts.site.translation_report(ctx.session)

    registry.schedule("graph-ingest", "every 15m", "graph.ingest")
    registry.schedule("distribute-site", "every 1h", "distribute.site")
    registry.schedule("distribute-cards", "every 1h", "distribute.cards")
    registry.schedule("distribute-digest", "daily 07:00", "distribute.digest")
    registry.schedule("i18n-report", "daily 04:30", "i18n.report")


def build_registry(parts: Parts) -> JobRegistry:
    """The standalone worker's registry: the library jobs plus email delivery for the newsletter."""
    registry = JobRegistry()
    register_notify_jobs(registry, parts.notifier)
    register(registry, parts)
    return registry
