"""Distribution and translation work over what the CMS published: site files, share cards, the weekly
newsletter and a translation coverage report."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.distribute import (
    NEWS_SITEMAP_URLS,
    Item,
    Recipient,
    card_key,
    news_sitemap,
    render_card,
    robots_txt,
    send_digest,
    sitemap,
    sitemap_index,
    sitemap_name,
    sitemap_pages,
)
from tsp.i18n import Catalog, missing_languages
from tsp.notify import Notifier
from tsp.notify.models import EmailPreference

from .content import published_items
from .settings import Settings

log = logging.getLogger("tsp_worker.site")

SITE_PREFIX = "site/"  # where the generated robots.txt and sitemaps go in the object store
REPORT_PREFIX = "reports/i18n/"
SITEMAP_URLS = 50_000  # the most one sitemap file may list


@dataclass
class CardRun:
    rendered: int = 0
    existing: int = 0
    failed: list[str] = field(default_factory=list)  # "<item id>/<lang>: reason"


@dataclass
class SiteJobs:
    """The work behind the ``distribute.*`` and ``i18n.*`` jobs. ``store`` is any object store with
    ``head``, ``get`` and ``write`` (``tsp.storage.LocalObjectStore`` or ``S3ObjectStore``)."""

    settings: Settings
    store: Any
    catalog: Catalog
    notifier: Notifier | None = None

    async def items(
        self, session: AsyncSession, since: datetime | None = None, *, limit: int = 5000
    ) -> list[Item]:
        s = self.settings
        return await published_items(
            session, s.org_id, since=since, paywalled_types=s.paywalled_types, limit=limit
        )

    # -- distribute ----------------------------------------------------------------------------

    async def publish_files(
        self, session: AsyncSession, now: datetime | None = None
    ) -> dict[str, int]:
        """Write robots.txt, the sitemap index, one sitemap per language (split into pages when it
        has more than ``sitemap_page_size`` URLs, each entry with ``hreflang`` alternates and
        ``x-default``) and the news sitemap under ``site/``. Serve them from your site's root (or a CDN path). Returns URLs listed per file."""
        s, now = self.settings, now or datetime.now(UTC)
        items = await self.items(session, limit=SITEMAP_URLS)
        langs = list(s.languages)
        pages = sitemap_pages(items, langs, page_size=s.sitemap_page_size)
        files: dict[str, tuple[str, int]] = {
            "robots.txt": (robots_txt(s.site_url, sitemaps=[f"{s.site_url}/sitemap.xml"]), 0),
            "sitemap.xml": (sitemap_index(s.site_url, langs, pages=pages), sum(pages.values()) + 1),
            "sitemap-news.xml": (
                news_sitemap(items, s.site_url, langs, s.site_name, now=now),
                min(
                    NEWS_SITEMAP_URLS,
                    sum(
                        len([lg for lg in i.languages if lg in langs])
                        for i in items
                        if i.published_at >= now - timedelta(days=2)
                    ),
                ),
            ),
        }
        for lang in langs:
            total = sum(1 for i in items if lang in i.variants)
            for page in range(1, pages[lang] + 1):
                files[sitemap_name(lang, page)] = (
                    sitemap(
                        items, s.site_url, langs, lang=lang, default_lang=s.default_lang,
                        page=page, page_size=s.sitemap_page_size,
                    ),
                    min(s.sitemap_page_size, total - (page - 1) * s.sitemap_page_size),
                )  # fmt: skip
        for name, (body, _) in files.items():
            ctype = "text/plain" if name.endswith(".txt") else "application/xml"
            await self.store.write(SITE_PREFIX + name, body.encode(), ctype)
        return {name: n for name, (_, n) in files.items()}

    async def render_cards(self, session: AsyncSession, *, limit: int = 200) -> CardRun:
        """A share card for every published item in every site language it has, at most ``limit``
        new ones per run. A card is stored under a key that changes with its text, so an edited title
        gets a new card and an unchanged one is never redrawn."""
        s, run = self.settings, CardRun()
        for item in await self.items(session):
            for lang in item.languages:
                if lang not in s.languages:
                    continue
                key = card_key(item, lang, s.site_name)
                if await self.store.head(key) is not None:
                    run.existing += 1
                    continue
                if run.rendered >= limit:
                    return run
                try:
                    png = render_card(item, lang, site_name=s.site_name)
                except Exception as e:  # e.g. Devanagari without libraqm: skip, keep going
                    run.failed.append(f"{item.id}/{lang}: {e}")
                    log.warning("share card for %s/%s failed: %s", item.slug, lang, e)
                    continue
                await self.store.write(key, png, "image/png")
                run.rendered += 1
        return run

    async def send_weekly_digest(
        self, session: AsyncSession, now: datetime | None = None
    ) -> dict[str, int]:
        """Queue the newsletter of the last seven days' items to every address that opted in to
        marketing mail. Nothing is queued in a week with nothing published. The notifier checks
        consent and suppression again when it delivers, and adds the unsubscribe link."""
        if self.notifier is None:
            raise RuntimeError("the weekly digest needs a notifier")
        s, now = self.settings, now or datetime.now(UTC)
        items = await self.items(session, since=now - timedelta(days=7))
        if not items:
            return {}
        emails = (
            await session.execute(
                select(
                    EmailPreference.email,
                    EmailPreference.lang,
                    EmailPreference.topics,
                    EmailPreference.send_hour,
                    EmailPreference.tz,
                )
                .where(EmailPreference.marketing.is_(True))
                .order_by(EmailPreference.email)
            )
        ).all()
        # A reader who chose a language we do not publish in gets the default one.
        recipients = [
            Recipient(
                email=e,
                lang=lang if lang in s.languages else s.default_lang,
                topics=frozenset(topics or ()),
                send_hour=send_hour,
                tz=tz,
            )
            for e, lang, topics, send_hour, tz in emails
        ]
        return await send_digest(
            session,
            self.notifier,
            self.catalog,
            items,
            recipients,
            languages=s.languages,
            default_lang=s.default_lang,
            now=now,
        )

    # -- i18n ----------------------------------------------------------------------------------

    async def translation_report(
        self, session: AsyncSession, day: date | None = None
    ) -> dict[str, Any]:
        """Which interface strings and which published items lack a site language. Written to
        ``reports/i18n/<day>.json`` and logged, as a checklist for translators."""
        s, day = self.settings, day or datetime.now(UTC).date()
        others = [lg for lg in s.languages if lg != s.default_lang]
        strings = {lg: self.catalog.missing(lg) for lg in others}
        items = [
            {"id": i.id, "slug": i.slug, "missing": gaps}
            for i in await self.items(session)
            if (gaps := missing_languages(s.languages, i.languages))
        ]
        report = {
            "day": day.isoformat(),
            "languages": list(s.languages),
            "default": s.default_lang,
            "strings_missing": strings,
            "items_missing": items,
        }
        await self.store.write(
            f"{REPORT_PREFIX}{day.isoformat()}.json",
            json.dumps(report, ensure_ascii=False, indent=2).encode(),
            "application/json",
        )
        counts = {lg: len(keys) for lg, keys in strings.items() if keys}
        if counts or items:
            log.warning(
                "translations missing: strings %s, %d published items without every language",
                counts,
                len(items),
            )
        return report
