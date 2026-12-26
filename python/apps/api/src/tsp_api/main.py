from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager, suppress
from importlib.resources import files
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import Depends, FastAPI
from tsp.accounts import Accounts, Sso, User
from tsp.accounts import api as accounts_api
from tsp.accounts.federation import CognitoFederation
from tsp.admin import AdminSettings, mount_admin
from tsp.ai import DEFAULT_RULES, LLMClient, llm_moderator, parse_embedding_models
from tsp.cache import NullCache
from tsp.cms import (
    LinkChecker,
    build_complaints_router,
    build_intake_router,
    build_public_router,
    http_fetcher,
    register_complaints_with_compliance,
)
from tsp.cms import build_bulk_router as cms_bulk_router
from tsp.cms import build_calendar_router as cms_calendar_router
from tsp.cms import build_links_router as cms_links_router
from tsp.cms import build_router as cms_router
from tsp.cms import register_jobs as cms_jobs
from tsp.cms.admin import CMS_VIEWS
from tsp.compliance import (
    ACTIVITY,
    CognitoIdentity,
    Compliance,
    LocalExportStore,
    Manifest,
    S3ExportStore,
    build_router,
    github_runs,
    make_guards,
)
from tsp.crawl import (
    ChainFetcher,
    CrawlService,
    CrawlSettings,
    HttpFetcher,
    RenderScaler,
    RenderTaskSpec,
    RobotsCache,
    build_render_router,
    register_render_scaler,
    safe_url,
)
from tsp.crawl import build_router as crawl_router
from tsp.crawl import register_jobs as crawl_jobs
from tsp.crawl import register_with_compliance as crawl_compliance
from tsp.engage import Blocklist, Length, Moderator, Replies, build_reactions_router
from tsp.engage import build_public_router as engage_public_router
from tsp.engage import build_replies_router as engage_replies_router
from tsp.engage import build_router as engage_router
from tsp.engage import build_staff_router as engage_staff_router
from tsp.engage import build_submissions_router as engage_submissions_router
from tsp.engage import register_jobs as engage_jobs
from tsp.engage import register_with_compliance as engage_compliance
from tsp.engage.admin import ENGAGE_VIEWS
from tsp.flags import Flags
from tsp.flags import build_router as flags_router
from tsp.growth import api as growth_api
from tsp.growth.admin import GROWTH_VIEWS
from tsp.growth.compliance import register_with_compliance as growth_compliance
from tsp.growth.feedback import register_with_compliance as feedback_compliance
from tsp.jobs import QueueMetrics, worker_lifespan
from tsp.metering import Rates, RateTable
from tsp.metering import build_router as metering_router
from tsp.notify import api as notify_api
from tsp.notify import build_webhooks_router, notify_user, push_to_user
from tsp.notify import register_with_compliance as notify_register
from tsp.payments import api as payments_api
from tsp.paywall import Paywall
from tsp.paywall import build_router as paywall_router
from tsp.paywall import register_jobs as paywall_jobs
from tsp.paywall import register_with_compliance as paywall_compliance
from tsp.paywall.admin import PAYWALL_VIEWS
from tsp.pipeline import Price
from tsp.pipeline.admin import PIPELINE_VIEWS
from tsp.server import (
    Settings,
    configure_logging,
    create_app,
    current_user,
    db_session,
    get_cache,
)
from tsp.storage import ClamdScanner, LocalObjectStore, S3ObjectStore, UploadPolicy, Uploads
from tsp.storage import build_router as storage_router
from tsp.storage import register_jobs as storage_jobs
from tsp.vector import (
    PgVectorStore,
    S3VectorStore,
    SearchMetrics,
    VectorConfig,
    VectorService,
    ai_embedder,
    hinglish_rewriter,
)
from tsp.vector import build_router as vector_router
from tsp.vector import register_jobs as vector_jobs
from tsp.vector import register_metrics_job as register_vector_metrics
from tsp.vector import register_with_compliance as vector_compliance

from . import content
from .ai import AiGateway, admin_notices, catalog_lifespan, register_catalog_jobs
from .ai import build_router as build_ai_router
from .ai_batches import register_batch_jobs
from .billing import build_payments, plans_path, sync_plans_on_start
from .cms import (
    Cms,
    auto_translate_settings,
    cms_settings,
    cms_translator,
    principal_dependency,
    story_access,
)
from .engage import (
    EngageModeration,
    engage_config,
    engage_limiters,
    engage_limits,
    reaction_limiter,
)
from .growth import build_feedback_hook, build_leads, optional_sub, set_first_touch, signed_up_at
from .notifications import (
    Hooks,
    build_notifier,
    build_push,
    build_registry,
    build_webhooks,
    document_webhooks,
    webhook_disabled_notice,
)
from .paywall_audit import audit_gift
from .routes import erase_notes, export_notes, gated, router
from .subscribers import subscriber_check, subscriber_plans

# Modules the sample API migrates when ``TSP_MIGRATE_MODULES`` is unset (the Dockerfile sets the
# same list).
MIGRATE_MODULES = (
    "tsp.audit",
    "tsp.compliance",
    "tsp.accounts",
    "tsp.payments",
    "tsp.jobs",
    "tsp.notify",
    "tsp.growth",
    "tsp.flags",
    "tsp.storage",
    "tsp.metering",
    "tsp.vector",
    "tsp.paywall",
    "tsp.crawl",
    "tsp.cms",
    "tsp.pipeline",
    "tsp.engage",
)


def sso_federation(settings: Any, env: Mapping[str, str] | None = None) -> CognitoFederation | None:
    """Single sign-on connections go into the user pool only when ``TSP_SSO_FEDERATION=1`` and
    the pool is known; the task role then needs the identity provider permissions."""
    e = os.environ if env is None else env
    if e.get("TSP_SSO_FEDERATION") != "1" or not settings.cognito_user_pool_id:
        return None
    return CognitoFederation(
        settings.cognito_user_pool_id, settings.auth_client_ids, settings.aws_region
    )


def _has_env(folder: Path) -> bool:
    return (folder / "env.py").is_file()


def migrations_location(env: Mapping[str, str] | None = None) -> Path:
    """The Alembic folder migrate-on-start runs: ``TSP_MIGRATIONS`` when set, else ``./migrations``,
    else the copy that ships inside the installed ``tsp_api`` package (a wheel or a tag install),
    else the checkout's ``apps/api/migrations``. Raises with what is missing when none has an
    ``env.py``."""
    env = os.environ if env is None else env
    named = env.get("TSP_MIGRATIONS")
    if named:
        if not _has_env(Path(named)):
            raise RuntimeError(
                f"TSP_MIGRATIONS={named} has no env.py; point it at an Alembic folder or unset it "
                "to use the migrations that ship with the API"
            )
        return Path(named)
    candidates = [
        Path("migrations"),
        Path(str(files("tsp_api") / "migrations")),
        Path(__file__).resolve().parents[2] / "migrations",
    ]
    for folder in candidates:
        if _has_env(folder):
            return folder
    raise RuntimeError(
        "TSP_MIGRATE_ON_START=1 but no migrations folder was found (looked in "
        + ", ".join(str(c) for c in candidates)
        + "); set TSP_MIGRATIONS to an Alembic folder with an env.py"
    )


def migrate_modules(env: Mapping[str, str] | None = None) -> list[str]:
    """``TSP_MIGRATE_MODULES`` (comma separated) when set, else :data:`MIGRATE_MODULES`; then any
    ``TSP_MIGRATE_EXTRA_MODULES`` not already listed (the deployed worker's tables)."""
    env = os.environ if env is None else env
    named = env.get("TSP_MIGRATE_MODULES")
    modules = list(MIGRATE_MODULES) if named is None else named.split(",")
    modules += env.get("TSP_MIGRATE_EXTRA_MODULES", "").split(",")
    return list(dict.fromkeys(m.strip() for m in modules if m.strip()))


def migrate_on_start(settings: Settings) -> None:
    """Apply migrations before serving. A failure crashes the container, so ECS's deployment
    circuit breaker rolls the release back and the previous version keeps running.

    Works from a checkout and from an installed package: the API's own migrations ship inside
    ``tsp_api`` and each module's inside its package (:func:`migrations_location`).

    With a separate owner (``DB_MIGRATE_USER`` or ``MIGRATION_DATABASE_URL``), migrations run as
    the owner and the role the app connects as (``DB_USER``) is then created or updated as an
    ordinary role with row access only, so row-level security binds (tsp.db.roles)."""
    from tsp.db import upgrade

    if os.environ.get("TSP_MIGRATE_ON_START") == "1" and settings.database_url:
        owner = settings.migration_database_url
        upgrade(
            owner or settings.database_url,
            migrations_location(),
            modules=migrate_modules(),
            app_url=settings.database_url if owner else None,
        )


def build_compliance(settings: Settings, **hooks: Any) -> Compliance:
    manifest_path = Path(settings.legal_manifest or "/app/legal/documents.json")
    manifest = Manifest.load(manifest_path) if manifest_path.exists() else None
    store = (
        S3ExportStore(settings.export_bucket, settings.aws_region)
        if settings.export_bucket
        else (LocalExportStore("/tmp/tsp-exports") if settings.env == "dev" else None)
    )
    identity = (
        CognitoIdentity(settings.cognito_user_pool_id, settings.aws_region)
        if settings.cognito_user_pool_id
        else None
    )
    c = Compliance(manifest, store=store, identity=identity, **hooks)
    c.register_exporter("notes", export_notes)
    c.register_eraser("notes", erase_notes)
    register_ci_evidence(c)
    return c


def register_ci_evidence(compliance: Compliance, env: Mapping[str, str] | None = None) -> None:
    """With ``EVIDENCE_GITHUB_REPO=owner/name``, each month's runs of the security and
    backup-drill workflows become audit evidence. A private repository also needs
    ``EVIDENCE_GITHUB_TOKEN``, a token that may only read Actions."""
    e = os.environ if env is None else env
    repo = e.get("EVIDENCE_GITHUB_REPO")
    if not repo:
        return
    token = e.get("EVIDENCE_GITHUB_TOKEN") or None
    for name, workflow in (
        ("security-scans", "security.yml"),
        ("backup-drills", "backup-drill.yml"),
    ):
        compliance.register_evidence(name, github_runs(repo, workflow, token=token), kind=ACTIVITY)


def build_uploads(settings: Settings) -> Uploads:
    bucket = os.environ.get("UPLOAD_BUCKET")
    policy = UploadPolicy(
        max_bytes=int(os.environ.get("UPLOAD_MAX_MB", "10")) * 1024 * 1024,
        org_quota_bytes=int(os.environ.get("UPLOAD_ORG_QUOTA_MB", "1024")) * 1024 * 1024,
    )
    store = (
        S3ObjectStore(bucket, settings.aws_region)
        if bucket
        else LocalObjectStore("/tmp/tsp-uploads")
    )
    # UPLOAD_CLAMD=host:port scans every upload with ClamAV before it becomes available.
    clamd = os.environ.get("UPLOAD_CLAMD", "").strip()
    if not clamd:
        return Uploads(store, policy)
    host, port = clamd.rsplit(":", 1) if ":" in clamd else (clamd, "3310")
    return Uploads(store, policy, scan=ClamdScanner(store, host, int(port)))


def build_rates(env: Mapping[str, str] | None = None) -> Rates | RateTable:
    """Credits per 1,000 tokens from ``AI_CREDITS_PER_1K_IN``, ``AI_CREDITS_PER_1K_OUT`` and
    ``AI_MIN_CREDITS_PER_REQUEST``, with rates per model from ``AI_MODEL_RATES`` (JSON) or the file
    named in ``AI_MODEL_RATES_FILE``: ``{"claude-*": {"in": 3, "out": 15}}``. A bad table stops
    the app at start rather than charging the wrong amount."""
    env = os.environ if env is None else env
    base = Rates(
        in_per_1k=float(env.get("AI_CREDITS_PER_1K_IN", "1")),
        out_per_1k=float(env.get("AI_CREDITS_PER_1K_OUT", "3")),
        min_charge=int(env.get("AI_MIN_CREDITS_PER_REQUEST", "1")),
    )
    raw = env.get("AI_MODEL_RATES") or (
        Path(env["AI_MODEL_RATES_FILE"]).read_text() if env.get("AI_MODEL_RATES_FILE") else ""
    )
    if not raw.strip():
        return base
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("AI_MODEL_RATES must be a JSON object of model names")
    return RateTable.parse(data, base)


def build_moderator(
    llm: LLMClient, env: Mapping[str, str] | None = None
) -> Callable[[list[dict[str, Any]]], Awaitable[str | None]] | None:
    """The gateway's content screen: off unless ``AI_MODERATION_MODEL`` names the model that
    judges. ``AI_MODERATION_RULES_FILE`` replaces the built-in rules."""
    env = os.environ if env is None else env
    model = env.get("AI_MODERATION_MODEL")
    if not model:
        return None
    rules_file = env.get("AI_MODERATION_RULES_FILE")
    return llm_moderator(
        llm, model, rules=Path(rules_file).read_text() if rules_file else DEFAULT_RULES
    )


def build_llm() -> LLMClient | None:
    """The model client, if any provider key is configured. TSP_AI_CATALOG points at a `tsp-ai verify` catalog."""
    catalog = os.environ.get("TSP_AI_CATALOG")
    if catalog and not Path(catalog).exists():
        raise FileNotFoundError(
            f"TSP_AI_CATALOG={catalog} does not exist; run `tsp-ai verify` or unset it"
        )
    client = LLMClient.from_env(catalog=catalog)
    # Embedding models without a verified catalog: TSP_AI_EMBEDDING_MODELS="openai:text-embedding-3-small:1536,..."
    spec = os.environ.get("TSP_AI_EMBEDDING_MODELS", "")
    for platform, models in parse_embedding_models(spec).items():
        if platform in client._router._providers:
            client._router.set_embedding_models(platform, models)
    return client if client._router._providers else None


@asynccontextmanager
async def llm_lifespan_cm(client: LLMClient) -> AsyncIterator[None]:
    try:
        yield
    finally:
        await client.close()


def llm_lifespan(client: LLMClient) -> Any:
    return lambda _app: llm_lifespan_cm(client)


def build_vector(
    settings: Settings,
    llm: LLMClient,
    uploads: Uploads,
    flags: Flags,
    payments: Any | None,
    webhooks: Any = None,
) -> VectorService:
    """Vector search over the app database (default) or S3 Vectors (VECTOR_BACKEND=s3vectors)."""
    cfg = VectorConfig(
        dims=int(os.environ.get("VECTOR_DIMS", "1024")),
        embed_model=os.environ.get("VECTOR_EMBED_MODEL", "text-embedding-3-small"),
    )
    store: Any
    if os.environ.get("VECTOR_BACKEND") == "s3vectors":
        store = S3VectorStore(os.environ["VECTOR_S3_BUCKET"], settings.aws_region, dims=cfg.dims)
    else:
        store = PgVectorStore()
    max_chunks = os.environ.get("VECTOR_MAX_CHUNKS_PER_ORG")

    async def limits(session: Any, org_id: str) -> dict[str, int | None]:
        feats = (await payments.entitlements(session, org_id)).features if payments else {}
        return {
            "vector_docs": feats.get("vector_docs"),
            "vector_chunks": feats.get("vector_chunks")
            or (int(max_chunks) if max_chunks else None),
        }

    return VectorService(
        store,
        ai_embedder(llm),
        config=cfg,
        reader=uploads.store.get,
        limits=limits,
        metrics=SearchMetrics(cloudwatch(settings)) if vector_metrics_on() else None,
        on_status=document_webhooks(webhooks) if webhooks is not None else None,
        rewrite_query=hinglish_rewriter(llm, hinglish)
        if (hinglish := vector_hinglish_model())
        else None,
    )


def vector_hinglish_model() -> str | None:
    """``VECTOR_HINGLISH_MODEL``: the model that writes Hindi typed in Latin letters in Devanagari
    before a search. Unset (the default) leaves queries as typed."""
    return os.environ.get("VECTOR_HINGLISH_MODEL") or None


def push_lifespan(push: Any) -> Any:
    """Close a client's connections (``aclose``) when the app stops: push, webhooks."""

    @asynccontextmanager
    async def run(_app: Any) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await push.aclose()

    return run


def vector_metrics_on() -> bool:
    """``VECTOR_METRICS=cloudwatch`` sends search latency and the ingest queue to CloudWatch."""
    return os.environ.get("VECTOR_METRICS") == "cloudwatch"


def jobs_metrics_on() -> bool:
    """``JOBS_METRICS=cloudwatch`` sends each job queue's age, due, running and dead counts to
    CloudWatch every minute (``tsp.jobs.metrics``)."""
    return os.environ.get("JOBS_METRICS") == "cloudwatch"


def cloudwatch(settings: Settings) -> Any:
    import boto3

    return boto3.client("cloudwatch", region_name=settings.aws_region)


def vector_lifespan(service: VectorService) -> Any:
    """Hand the service the app's database once the app has created it, and send its search
    metrics every minute while the app runs (when ``VECTOR_METRICS=cloudwatch``)."""

    @asynccontextmanager
    async def run(app: Any) -> AsyncIterator[None]:
        if getattr(app.state, "db", None) is not None:
            service.bind(app.state.db)
        task = asyncio.create_task(service.metrics.run()) if service.metrics else None
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

    return run


def build_crawl(vector: VectorService, payments: Any | None) -> CrawlService:
    """Website ingestion into ``vector``. Pages that need a browser go to the render worker only when
    ``CRAWL_RENDER=fargate`` (see docs/modules/crawl.md); otherwise ``render: always`` sources fail
    their pages with a clear message."""
    ua = os.environ.get("CRAWL_USER_AGENT") or CrawlSettings().user_agent
    http = HttpFetcher(user_agent=ua)
    cache = NullCache()  # replaced by the app's cache in crawl_lifespan

    async def limits(session: Any, org_id: str) -> dict[str, int | None]:
        feats = (await payments.entitlements(session, org_id)).features if payments else {}
        return {
            k: feats.get(k) for k in ("crawl_pages_month", "crawl_depth", "crawl_refresh_min_hours")
        }

    return CrawlService(
        vector,
        ChainFetcher(http),
        http,
        _robots(http, cache),
        cache,
        settings=CrawlSettings(user_agent=ua),
        limits=limits,
        render_remote=os.environ.get("CRAWL_RENDER") == "fargate",
    )


def _robots(http: HttpFetcher, cache: Any) -> RobotsCache:
    async def fetch_text(url: str) -> tuple[int, str]:
        raw = await http.fetch_raw(url)
        return raw.status, raw.body.decode("utf-8", errors="replace")

    return RobotsCache(cache, fetch_text)


def crawl_lifespan(service: CrawlService) -> Any:
    """Give the service the app's database and cache once the app has created them."""

    @asynccontextmanager
    async def run(app: Any) -> AsyncIterator[None]:
        if getattr(app.state, "db", None) is not None:
            service.bind(app.state.db)
        service.cache = app.state.cache
        service.robots = _robots(service.http, app.state.cache)
        try:
            yield
        finally:
            await service.http.aclose()

    return run


log = logging.getLogger(__name__)


def sso_lifespan(sso: Sso) -> Any:
    """On start, offer organizations' switched-on single sign-on again (a deploy may have reset
    the app clients). A failure is logged and does not stop the API starting."""

    @asynccontextmanager
    async def run(app: Any) -> AsyncIterator[None]:
        db = getattr(app.state, "db", None)
        if db is not None and sso.federation is not None:
            try:
                async with db.session() as s:
                    log.info(
                        "single sign-on offered again for %d organizations",
                        len(await sso.resync(s)),
                    )
            except Exception:
                log.exception("could not offer single sign-on providers again")
        yield

    return run


def paywall_lifespan(pw: Paywall) -> Any:
    """Use the app's cache for the shared-network detection once the app has created it."""

    @asynccontextmanager
    async def run(app: Any) -> AsyncIterator[None]:
        pw.cache = app.state.cache
        yield

    return run


def build_admin_settings(env: dict[str, str] | None = None) -> AdminSettings | None:
    """Staff console settings from the environment; None (console disabled) if not all are set."""
    e = dict(os.environ) if env is None else env
    keys = (
        "ADMIN_ISSUER",
        "ADMIN_CLIENT_ID",
        "ADMIN_CLIENT_SECRET",
        "ADMIN_DOMAIN",
        "ADMIN_EXTERNAL_URL",
    )
    if not all(e.get(k) for k in keys):
        return None
    return AdminSettings(
        issuer=e["ADMIN_ISSUER"],
        client_id=e["ADMIN_CLIENT_ID"],
        client_secret=e["ADMIN_CLIENT_SECRET"],
        domain=e["ADMIN_DOMAIN"],
        external_url=e["ADMIN_EXTERNAL_URL"],
        allowed_cidrs=[c.strip() for c in e.get("ADMIN_ALLOWED_CIDRS", "").split(",") if c.strip()],
        provider_prices=e.get("AI_PROVIDER_PRICES", ""),
    )


def invites_per_day(env: Mapping[str, str] | None = None) -> int | None:
    """``INVITES_PER_DAY``: invites one organization may create in any 24 hours (default 50);
    ``0`` turns the cap off. Each invite can send an email to any address."""
    e = os.environ if env is None else env
    n = int(e.get("INVITES_PER_DAY", "50"))
    return n if n > 0 else None


def build_app(
    *,
    engage_moderators: Sequence[Moderator] | None = None,
    engage_prompt_dirs: Sequence[str | Path] = (),
    engage_prices: Mapping[str, Price] | None = None,
) -> FastAPI:
    """The sample API. A product that installs the kit can pass its own engage moderation rubric:
    ``engage_moderators`` (replacing the defaults), ``engage_prompt_dirs`` (prompt files for
    their prompt keys) and ``engage_prices`` (any other model they call); see
    :class:`tsp_api.engage.EngageModeration`."""
    settings = Settings.from_env()
    notifier = build_notifier()
    # Push (FCM_SERVICE_ACCOUNT): take decisions and credit alerts also reach registered devices.
    push = build_push()
    send_push = push_to_user(push) if push is not None else None
    # Signed, retried webhooks to the URLs an organization's admins register (/orgs/{id}/webhooks);
    # payments, vector documents and AI credits send their events to them.
    webhooks = build_webhooks()
    hooks = Hooks(notifier, notifier.base_url, webhooks)
    compliance = build_compliance(settings, on_deletion_requested=hooks.deletion_requested)
    accounts = Accounts(
        invite_hook=hooks.invite,
        user_created_hook=hooks.user_created,
        invites_per_day=invites_per_day(),
    )
    accounts.register_with_compliance(compliance)
    webhooks.on_disabled = webhook_disabled_notice(accounts, notify_user)
    payments = build_payments(on_receipt=hooks.receipt, on_payment_failed=hooks.payment_failed)
    if payments:  # an account deletion that closes an organization also stops its billing
        accounts.org_closed_hook = payments.close_org
        if os.environ.get("ENFORCE_SEATS") == "1":
            # Off by default: the sample's free plan says one seat, and until now that was not enforced.
            accounts.seat_limit_hook = (
                payments.seat_limit
            )  # a plan's features["seats"] caps members
    llm = build_llm()
    registry = build_registry(notifier, compliance=compliance, payments=payments)
    if llm is not None:
        register_catalog_jobs(
            registry, llm, free_only=os.environ.get("AI_VERIFY_FREE_ONLY", "1") == "1"
        )
        register_batch_jobs(registry, llm)
    flags = Flags()
    cms = Cms(cms_settings(), notifier, push=send_push, webhooks=webhooks)
    # CMS_AUTO_TRANSLATE=hi,fr drafts those languages for items that lack them (needs a model).
    auto_langs, auto_limit = auto_translate_settings()
    # CMS_CHECK_LINKS=1 checks the links of published stories every day (and serves /cms/links).
    site_url = os.environ.get("SITE_URL", "http://localhost:8000")
    link_fetcher = http_fetcher(safe_url) if os.environ.get("CMS_CHECK_LINKS") == "1" else None
    cms_jobs(
        registry,
        flags=flags,
        desk=cms.desk,
        translate=cms_translator(llm) if llm is not None and auto_langs else None,
        translate_languages=auto_langs,
        translate_limit=auto_limit,
        link_fetcher=link_fetcher,
        site_url=site_url,
        checks=cms.checks,
        lifecycle=cms.settings.lifecycle,
        notify_review_due=cms.notify_review_due,
        on_change=cms.on_change,
        translation_memory=cms.settings.translation_memory,
    )
    engage_cfg = engage_config()
    engage_compliance(compliance)
    engage_jobs(registry, min_k=engage_cfg.min_k, bins=engage_cfg.bins)
    # One subscriber check for the paywall and for submissions (None when payments are off).
    entitled = subscriber_check(accounts, payments, subscriber_plans())
    moderation = (
        EngageModeration(
            engage_cfg,
            llm,
            flags,
            cms.desk,
            entitled,
            moderators=engage_moderators,
            prompt_dirs=engage_prompt_dirs,
            prices=engage_prices,
            email=notifier.queue,
            push=send_push,
        )
        if llm is not None
        else None
    )
    if moderation is not None:
        moderation.runner.register(registry)
    uploads = build_uploads(settings)
    uploads.register_with_compliance(compliance)
    storage_jobs(registry, uploads)
    vector = (
        build_vector(settings, llm, uploads, flags, payments, webhooks) if llm is not None else None
    )
    if vector is not None:
        vector_jobs(registry, vector)
        vector_compliance(compliance, vector)
        if vector_metrics_on():
            register_vector_metrics(registry, cloudwatch(settings))
    crawl = build_crawl(vector, payments) if vector is not None else None
    if crawl is not None:
        crawl_jobs(registry, crawl)
        render_spec = RenderTaskSpec.from_env()
        if render_spec is not None:  # CRAWL_RENDER=fargate: start the render worker when pages wait
            import boto3

            register_render_scaler(
                registry,
                RenderScaler(
                    boto3.client("ecs", region_name=settings.aws_region),
                    render_spec,
                    cloudwatch(settings),  # queue age, dead jobs and start failures
                ),
            )
        crawl_compliance(compliance, crawl)
    # Stage 0 runs jobs inside the API process (no memory for a second container); set
    # TSP_JOBS_INLINE=0 when you run `tsp-jobs worker` separately.
    inline = os.environ.get("TSP_JOBS_INLINE", "1") == "1"
    background: list[Any] = [worker_lifespan(registry)] if inline else []
    if jobs_metrics_on():  # read from the database, so it works whether or not jobs run here
        background.append(QueueMetrics(cloudwatch(settings)).lifespan())
    if vector is not None:
        background.insert(0, vector_lifespan(vector))  # before the worker starts taking jobs
    if crawl is not None:
        background.insert(0, crawl_lifespan(crawl))
    if moderation is not None:
        background.insert(0, moderation.lifespan())
    if llm is not None:
        background.insert(0, llm_lifespan(llm))
        background.append(catalog_lifespan(llm))
    paywall = (
        Paywall(os.environ["PAYWALL_SECRET"], NullCache(), entitled=entitled, on_gift=audit_gift)
        if os.environ.get("PAYWALL_SECRET")
        else None
    )
    if paywall is not None:
        paywall_compliance(compliance)
        paywall_jobs(registry, paywall)
        background.insert(0, paywall_lifespan(paywall))
    if push is not None:
        background.append(push_lifespan(push))
    webhooks.register_jobs(registry)
    background.append(push_lifespan(webhooks))
    sso = Sso(accounts, federation=sso_federation(settings))
    background.append(sso_lifespan(sso))
    app = create_app(settings, background=background)
    app.state.engage_moderation = moderation
    app.state.webhooks = webhooks
    app.state.compliance, app.state.accounts, app.state.payments, app.state.notifier = (
        compliance,
        accounts,
        payments,
        notifier,
    )

    async def email_of(session: Any, sub: str) -> str | None:
        user = await session.get(User, sub)
        return user.email if user else None

    notify_register(compliance, email_of)
    register_complaints_with_compliance(compliance, email_of)
    feedback_compliance(compliance)
    growth_compliance(compliance, email_of)
    leads, captcha = build_leads(notifier)
    consent, active = make_guards(compliance, current_user, db_session)
    app.include_router(
        build_router(compliance, current_user, db_session), prefix=settings.api_prefix
    )

    async def sso_route_allow(client: str) -> bool:
        cache = getattr(app.state, "cache", None)
        return cache is None or await cache.allow(f"sso-route:{client}", 30, 60)

    # ``active`` rather than ``current_user``: an account awaiting deletion is refused on every route
    # that acts for a signed-in account (the compliance routes above stay open, to cancel).
    api = accounts_api.build(
        accounts,
        active,
        db_session,
        sso=sso,
        sso_route_allow=sso_route_allow,
    )
    app.include_router(api.router, prefix=settings.api_prefix, dependencies=[Depends(active)])
    app.include_router(api.public, prefix=settings.api_prefix)
    app.include_router(
        notify_api.build_router(notifier, api.account, db_session), prefix=settings.api_prefix
    )
    app.include_router(
        build_webhooks_router(webhooks, api.org_member, db_session),
        prefix=settings.api_prefix,
        dependencies=[Depends(active)],
    )
    app.include_router(
        growth_api.build_router(
            leads,
            captcha,
            get_cache,
            api.account,
            optional_sub,
            db_session,
            set_attribution=set_first_touch,
            signed_up_at=signed_up_at,
            on_feedback=build_feedback_hook(notifier),
        ),
        prefix=settings.api_prefix,
    )
    if payments:

        async def managed_orgs(session, sub):  # billing is managed by owners and admins
            return [
                o.id
                for o, role in await accounts.list_orgs(session, sub)
                if role in ("owner", "admin")
            ]

        payments.register_with_compliance(compliance, managed_orgs)
        # The webhook route has no user; the rest need a signed-in account and an org role.
        app.include_router(
            payments_api.build_router(payments, api.account, api.org_member, db_session),
            prefix=settings.api_prefix,
        )
    app.include_router(flags_router(flags, api.account, db_session), prefix=settings.api_prefix)
    app.include_router(
        storage_router(uploads, api.account, api.org_member, db_session), prefix=settings.api_prefix
    )
    app.include_router(metering_router(api.org_member, db_session), prefix=settings.api_prefix)
    if llm is not None:
        gateway = AiGateway(
            llm,
            accounts,
            flags,
            payments,
            rates=build_rates(),
            default_rpm=int(os.environ.get("AI_DEFAULT_RPM", "20")),
            moderate=build_moderator(llm),
            vector=vector,
            low_balance_at=int(os.environ.get("AI_LOW_CREDITS_AT", "100")),
            # In-app always; email too with AI_CREDIT_EMAILS=1 (links to the organization's
            # billing page in the web app).
            on_balance=admin_notices(
                accounts,
                notify_user,
                email=notifier.queue if os.environ.get("AI_CREDIT_EMAILS", "0") == "1" else None,
                url=f"{notifier.base_url.rstrip('/')}/app/orgs/{{org_id}}/billing",
                push=send_push,
                webhooks=webhooks,
            ),
        )
        app.state.ai_gateway = gateway
        app.include_router(build_ai_router(gateway), prefix=settings.api_prefix)
    # Editors and reviewers (organization owners and admins) work through /api/cms; readers see the
    # corrections log and send complaints through /api/public/cms when CMS_PUBLIC_ORG is set.
    cms_principal = principal_dependency(accounts, api.account, db_session)
    app.include_router(
        cms_router(
            cms_principal,
            db_session,
            cms.service,
            translate=cms_translator(llm) if llm is not None else None,
        ),
        prefix=settings.api_prefix,
    )
    app.include_router(
        cms_calendar_router(cms_principal, db_session, cms.service), prefix=settings.api_prefix
    )
    app.include_router(
        cms_bulk_router(cms_principal, db_session, cms.service), prefix=settings.api_prefix
    )
    app.include_router(
        build_complaints_router(cms_principal, db_session, cms.desk), prefix=settings.api_prefix
    )
    if cms.settings.public_org:
        app.include_router(
            build_public_router(
                db_session,
                cms.settings.public_org,
                base_url=notifier.base_url,
                timezone=cms.settings.timezone,
                service_factory=cms.service,
                access=(
                    story_access(
                        paywall,
                        optional_sub,
                        db_session,
                        secure_cookie=settings.env != "dev",
                        receipts=True,  # engage is always mounted below
                    )
                    if paywall is not None
                    else None
                ),
            ),
            prefix=settings.api_prefix,
        )

        async def human(token: str | None, ip: str | None) -> bool:
            return await captcha.verify(token, ip)

        app.include_router(
            build_intake_router(
                db_session,
                cms.settings.public_org,
                cms.desk,
                get_cache,
                captcha=human if captcha.enabled else None,
            ),
            prefix=settings.api_prefix,
        )
    # Readers: polls, read receipts, streaks and points; takes with moderation need an AI provider.
    limits = engage_limits()
    allow_ping, allow_submit = engage_limiters(app.state, limits)
    app.include_router(
        engage_router(api.account, db_session, engage_cfg, allow_ping=allow_ping),
        prefix=settings.api_prefix,
    )
    if link_fetcher is not None:
        app.include_router(
            cms_links_router(
                cms_principal,
                db_session,
                lambda s: LinkChecker(s, link_fetcher, site_url=site_url),
            ),
            prefix=settings.api_prefix,
        )
    app.include_router(
        build_reactions_router(
            api.account,
            db_session,
            engage_cfg,
            allow_react=reaction_limiter(app.state, limits),
        ),
        prefix=settings.api_prefix,
    )
    app.include_router(
        engage_staff_router(cms_principal, db_session, engage_cfg), prefix=settings.api_prefix
    )
    app.include_router(engage_public_router(db_session, engage_cfg), prefix=settings.api_prefix)
    if moderation is not None:
        app.include_router(
            engage_submissions_router(
                api.account,
                db_session,
                moderation.submissions,
                cms_principal,
                allow_submit=allow_submit,
            ),
            prefix=settings.api_prefix,
        )
        if engage_cfg.reply_depth > 0:
            reply_checks: list[Moderator] = [
                Length(min_chars=3, max_chars=engage_cfg.reply_max_chars),
                *[m for m in moderation.moderators if isinstance(m, Blocklist)],
            ]

            def replies_for(s: Any) -> Replies:
                return Replies(
                    s,
                    engage_cfg,
                    reply_checks,
                    can_reply=moderation.submissions(s).can_submit,
                )

            app.include_router(
                engage_replies_router(
                    api.account, db_session, replies_for, cms_principal, allow_reply=allow_submit
                ),
                prefix=settings.api_prefix,
            )
    if vector is not None:

        async def vector_killed(s: Any) -> bool:
            return await flags.killed(s, "vector")

        app.state.vector = vector
        app.include_router(
            vector_router(vector, api.account, api.org_member, db_session, killed=vector_killed),
            prefix=settings.api_prefix,
        )
    if crawl is not None:

        async def crawl_killed(s: Any) -> bool:
            return await flags.killed(s, "crawl")

        app.state.crawl = crawl
        app.include_router(
            crawl_router(crawl, api.account, api.org_member, db_session, killed=crawl_killed),
            prefix=settings.api_prefix,
        )
        render_token = os.environ.get("CRAWL_RENDER_TOKEN")
        if render_token and crawl.render_remote:
            # Under the API prefix, because that is all the edge forwards and the render worker runs
            # outside the VPC. The bearer token is the only credential and opens only these routes.
            app.include_router(build_render_router(crawl, render_token), prefix=settings.api_prefix)
    if paywall is not None:
        app.state.paywall = paywall
        app.include_router(
            paywall_router(
                paywall, api.account, optional_sub, db_session, secure_cookie=settings.env != "dev"
            ),
            prefix=settings.api_prefix,
        )
    if content.enabled():
        content.mount_content_routes(
            app,
            prefix=settings.api_prefix,
            accounts=accounts,
            account=api.account,
            org_member=api.org_member,
            session=db_session,
        )
    app.state.flags = flags
    # Demo routes: refuse accounts pending deletion; writes also need accepted terms and privacy.
    app.include_router(router, prefix=settings.api_prefix, dependencies=[Depends(active)])
    app.include_router(
        gated,
        prefix=settings.api_prefix,
        dependencies=[Depends(active), Depends(consent("terms", "privacy"))],
    )
    admin = build_admin_settings()
    if admin and settings.database_url:
        mount_admin(
            app,
            settings=admin,
            database_url=settings.database_url,
            accounts=accounts,
            compliance=compliance,
            payments=payments,
            flags=flags,
            extra_views=[*CMS_VIEWS, *ENGAGE_VIEWS, *PIPELINE_VIEWS, *PAYWALL_VIEWS, *GROWTH_VIEWS],
        )
    return app


def main() -> None:
    configure_logging()
    settings = Settings.from_env()
    migrate_on_start(settings)
    payments, plans = build_payments(), plans_path()
    if payments and plans and settings.database_url:
        import asyncio

        asyncio.run(sync_plans_on_start(payments, settings.database_url, plans))
    uvicorn.run(
        build_app(),
        host=os.environ.get(
            "TSP_HOST", "0.0.0.0"
        ),  # reachable only via the CloudFront-restricted SG
        port=int(os.environ.get("TSP_PORT", "8000")),
        log_config=None,
        # tsp.server's TrustedProxyMiddleware reads the forwarding headers; uvicorn's own handling
        # with every proxy trusted would take the client-chosen leftmost X-Forwarded-For entry.
        proxy_headers=False,
    )


if __name__ == "__main__":
    main()
