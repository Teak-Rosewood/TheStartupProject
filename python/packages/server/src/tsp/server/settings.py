from __future__ import annotations

import os
from collections.abc import Mapping
from urllib.parse import quote

from pydantic import BaseModel, Field
from tsp.telemetry import TelemetryConfig


def _split(value: str | None) -> list[str]:
    return [p.strip() for p in (value or "").split(",") if p.strip()]


def _database_url(e: Mapping[str, str], url: str = "DATABASE_URL", user: str = "DB") -> str | None:
    """``DATABASE_URL``, or one built from ``DB_HOST/PORT/NAME/USER/PASSWORD``.

    ECS injects the credentials from Secrets Manager as separate variables (it cannot compose a
    URL), and the same variables work for the host container, RDS and Aurora. ``url`` and ``user``
    pick another pair (the migration owner's ``MIGRATION_DATABASE_URL`` / ``DB_MIGRATE_USER``);
    host, port and name are shared.
    """
    if e.get(url):
        return e[url]
    login, password = e.get(f"{user}_USER"), e.get(f"{user}_PASSWORD")
    if not (e.get("DB_HOST") and login and password):
        return None
    return (
        f"postgresql://{quote(login, safe='')}:{quote(password, safe='')}"
        f"@{e['DB_HOST']}:{e.get('DB_PORT', '5432')}/{e.get('DB_NAME', 'app')}"
    )


class Settings(BaseModel):
    """Everything the app needs, read from environment variables (ECS injects them from SSM)."""

    env: str = "dev"
    api_prefix: str = "/api"
    # When set, every request except /health must carry `X-Origin-Verify: <value>` (set by CloudFront).
    origin_verify: str | None = Field(default=None, repr=False)
    # The app's own connection. In production that is an ordinary role, so row-level security
    # binds (tsp.db.roles); migrations run as the owner from migration_database_url.
    database_url: str | None = Field(default=None, repr=False)
    # The schema owner, for migrations only (MIGRATION_DATABASE_URL or DB_MIGRATE_USER/_PASSWORD).
    # Unset: migrations use database_url and no separate app role is provisioned (local dev).
    migration_database_url: str | None = Field(default=None, repr=False)
    cache_url: str | None = Field(default=None, repr=False)
    dynamodb_table: str | None = None
    dynamodb_endpoint: str | None = None
    aws_region: str | None = None
    auth_issuer: str | None = None
    cognito_user_pool_id: str | None = None
    export_bucket: str | None = None
    legal_manifest: str | None = None
    auth_client_ids: list[str] = []
    cors_origins: list[str] = []
    # How many proxies in front of the app append to X-Forwarded-For (CloudFront straight to the
    # task: 1). Only the entry this many from the right is trusted as the viewer's address; 0 means
    # nothing is in front and the header is ignored.
    trusted_proxy_hops: int = Field(default=1, ge=0)
    # Largest request body the app reads (TSP_MAX_BODY_BYTES); bigger ones get 413. 0: no cap.
    # Uploads go straight to S3, so API bodies are JSON and small.
    max_body_bytes: int = Field(default=1024 * 1024, ge=0)
    # Tracing and the error-tracker hook; everything off unless the environment turns it on.
    telemetry: TelemetryConfig = TelemetryConfig()

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> Settings:
        e = os.environ if environ is None else environ
        return cls(
            env=e.get("TSP_ENV", "dev"),
            api_prefix=e.get("TSP_API_PREFIX", "/api"),
            origin_verify=e.get("TSP_ORIGIN_VERIFY") or None,
            database_url=_database_url(e),
            migration_database_url=_database_url(e, "MIGRATION_DATABASE_URL", "DB_MIGRATE"),
            cache_url=e.get("CACHE_URL") or None,
            dynamodb_table=e.get("DYNAMODB_TABLE") or None,
            dynamodb_endpoint=e.get("DYNAMODB_ENDPOINT") or None,
            aws_region=e.get("AWS_REGION") or e.get("AWS_DEFAULT_REGION") or None,
            auth_issuer=e.get("AUTH_ISSUER") or None,
            cognito_user_pool_id=e.get("COGNITO_USER_POOL_ID") or None,
            export_bucket=e.get("EXPORT_BUCKET") or None,
            legal_manifest=e.get("TSP_LEGAL_MANIFEST") or None,
            auth_client_ids=_split(e.get("AUTH_CLIENT_IDS")),
            cors_origins=_split(e.get("CORS_ORIGINS")),
            trusted_proxy_hops=int(e.get("TSP_TRUSTED_PROXY_HOPS") or 1),
            max_body_bytes=int(e.get("TSP_MAX_BODY_BYTES") or 1024 * 1024),
            telemetry=TelemetryConfig.from_env(e),
        )
