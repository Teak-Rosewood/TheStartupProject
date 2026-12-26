"""Settings for the sample worker, read from the environment."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

from tsp.server.settings import database_url


def _list(value: str | None, default: tuple[str, ...] = ()) -> tuple[str, ...]:
    if value is None:
        return default
    return tuple(v.strip() for v in value.split(",") if v.strip())


@dataclass(frozen=True)
class Settings:
    """What the worker needs to know. Every field has an environment variable (see ``from_env``)."""

    database_url: str = ""
    # The schema owner, for ``migrate`` only; with it, the DATABASE_URL user becomes an ordinary
    # role with row access only, so row-level security binds (tsp.db.roles).
    migration_database_url: str = ""
    org_id: str = "sample"  # the organization whose topics, graph and published items the jobs use
    site_url: str = "http://localhost:8000"
    site_name: str = "Sample site"
    languages: tuple[str, ...] = ("en", "hi")
    default_lang: str = "en"
    sitemap_page_size: int = 50_000  # URLs per sitemap file; a longer language list is split
    source_keys: tuple[str, ...] = ("recipes-sample",)  # sources that feed the graph and trends
    source_stream: str = "recipes"
    trend_feeds: tuple[
        str, ...
    ] = ()  # RSS/Atom feeds for the feed volume and emerging terms signals
    gdelt: bool = False  # add the GDELT coverage signal (calls api.gdeltproject.org)
    paywalled_types: tuple[str, ...] = ()  # CMS item types marked as gated in structured data
    data_dir: str = "./worker-data"  # local files: generated site files, share cards, reports, raw
    bucket: str | None = None  # S3 bucket instead of ``data_dir`` for generated files
    sources_bucket: str | None = None  # S3 bucket for raw source files
    cache_url: str | None = None
    digest_weekday: int = 0  # Monday; the weekly newsletter goes out on this day (UTC)
    i18n_dirs: tuple[
        str, ...
    ] = ()  # extra message catalog directories (``<dir>/<lang>/messages.po``)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        e = os.environ if env is None else env
        d = cls()
        languages = _list(e.get("SITE_LANGUAGES"), d.languages)
        default_lang = e.get("SITE_DEFAULT_LANG", languages[0] if languages else d.default_lang)
        return cls(
            database_url=database_url(e) or "",
            migration_database_url=database_url(e, "MIGRATION_DATABASE_URL", "DB_MIGRATE") or "",
            org_id=e.get("WORKER_ORG_ID", d.org_id),
            site_url=e.get("SITE_URL", d.site_url).rstrip("/"),
            site_name=e.get("SITE_NAME", d.site_name),
            languages=languages,
            default_lang=default_lang,
            sitemap_page_size=max(1, int(e.get("SITEMAP_PAGE_SIZE", d.sitemap_page_size))),
            source_keys=_list(e.get("WORKER_SOURCES"), d.source_keys),
            source_stream=e.get("WORKER_SOURCE_STREAM", d.source_stream),
            trend_feeds=_list(e.get("TRENDS_FEEDS")),
            gdelt=e.get("TRENDS_GDELT") == "1",
            paywalled_types=_list(e.get("PAYWALLED_TYPES")),
            data_dir=e.get("TSP_WORKER_DIR", d.data_dir),
            bucket=e.get("TSP_WORKER_BUCKET") or None,
            sources_bucket=e.get("TSP_SOURCES_BUCKET") or None,
            cache_url=e.get("CACHE_URL") or None,
            digest_weekday=int(e.get("DIGEST_WEEKDAY", d.digest_weekday)),
            i18n_dirs=_list(e.get("I18N_DIRS")),
        )
