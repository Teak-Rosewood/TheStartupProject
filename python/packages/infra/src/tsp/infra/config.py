"""One pydantic model describes one environment. Everything else is derived from it."""

from __future__ import annotations

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

# Memory of the Graviton instance types the host can run on, in MiB. Other types are not checked.
INSTANCE_MEMORY_MIB = {
    "t4g.nano": 512,
    "t4g.micro": 1024,
    "t4g.small": 2048,
    "t4g.medium": 4096,
    "t4g.large": 8192,
    "t4g.xlarge": 16384,
    "t4g.2xlarge": 32768,
}
# Left for the kernel, Docker and the ECS agent: containers get the instance memory minus this.
HOST_RESERVED_MIB = 256
# The pgBackRest sidecar next to the host Postgres container (database.py).
BACKUP_SIDECAR_MIB = 128


class DomainConfig(BaseModel):
    """Names served by this environment. DNS stays at the registrar; see docs/aws/03."""

    app: str = Field(description="Public site, e.g. app.example.com")
    auth: str | None = Field(
        default=None, description="Cognito custom domain, e.g. auth.example.com"
    )


class ComputeConfig(BaseModel):
    instance_type: str = "t4g.small"
    data_volume_gb: int = Field(default=40, ge=10)
    # The ECS-optimized Amazon Linux 2023 image has a 30 GB root snapshot: EC2 refuses to launch
    # the host on anything smaller.
    root_volume_gb: int = Field(default=30, ge=30)
    container_port: int = 8000
    # Index into the VPC's AZs. The EBS data volume is AZ-bound, so stage 0 pins the host to one.
    az_index: int = Field(default=0, ge=0)
    # Stage 2: internal ALB + CloudFront VPC origin + multi-AZ ASG. See docs/aws/10.
    load_balancer: bool = False
    api_cpu: int = 512
    api_memory_mib: int = 512


class WorkerConfig(BaseModel):
    """The sample worker (python/apps/worker) as a second service on the host, on the API's
    database (docs/aws/02-compute.md#the-sample-worker). Off by default."""

    enabled: bool = False
    # 0 stops the service and keeps its tables. Once deployed, leave ``enabled`` on: the API can
    # no longer migrate a database that holds tables it has not been told about.
    desired_count: int = Field(default=1, ge=0, le=1)
    cpu: int = 256
    memory_mib: int = Field(default=384, ge=128)
    org_id: str = Field(
        default="sample", min_length=1
    )  # whose topics, graph and published items the jobs use


class DatabaseConfig(BaseModel):
    # host: Postgres container on the EC2 host (stage 0). rds / aurora: managed (stage 1 / 4).
    mode: Literal["host", "rds", "aurora"] = "host"
    # Keep the host container running next to a managed database during a migration window.
    keep_host_container: bool = False
    name: str = "app"
    # The owner: creates the database, runs migrations, owns every table (a superuser in the host
    # container). The API itself connects as app_username, an ordinary role the API provisions
    # after migrating, so row-level security binds (tsp.db.roles, docs/aws/05-sql.md).
    username: str = "app"
    app_username: str = Field(default="tsp_app", pattern=r"^[a-z_][a-z0-9_]{0,62}$")
    memory_mib: int = 768
    full_backup_retention: int = Field(default=4, ge=1, description="weekly full backups kept")
    snapshot_retention: int = Field(
        default=7, ge=1, le=1000, description="daily EBS snapshots of the data volume kept"
    )
    rds_instance_class: str = "db.t4g.micro"
    rds_storage_gb: int = Field(default=20, ge=20)

    @model_validator(mode="after")
    def _app_role_is_not_the_owner(self) -> DatabaseConfig:
        if self.app_username == self.username:
            raise ValueError("database.app_username must differ from the owner's username")
        return self


class CacheConfig(BaseModel):
    mode: Literal["host", "elasticache", "none"] = "host"
    maxmemory_mb: int = 256
    memory_mib: int = 320


class AuthConfig(BaseModel):
    # A custom auth domain needs a certificate validated by DNS at your registrar (docs/aws/04).
    custom_domain: bool = False
    # Enable once the matching secret exists in AWS Secrets Manager (docs/aws/04).
    google: bool = False
    apple: bool = False
    # Verified SES sender, e.g. no-reply@example.com. None uses Cognito's built-in sender (50/day),
    # which cannot send sign-in codes: email one-time codes are offered only once this is set.
    ses_from: str | None = None
    # Organizations bring their own SAML or OIDC sign-in (docs/modules/accounts-admin.md): the API
    # gets TSP_SSO_FEDERATION=1 and may manage identity providers and app clients in this pool.
    sso: bool = False


class AdminConfig(BaseModel):
    """Staff console (docs/aws/04-auth.md): its own Cognito pool with required MFA."""

    enabled: bool = True
    # Restrict the console to these networks (e.g. your office VPN). Empty = any address.
    allowed_cidrs: list[str] = []


class SellerConfig(BaseModel):
    """Your company as it appears on GST invoices."""

    legal_name: str
    gstin: str
    address: str
    state_code: str = Field(pattern=r"^\d{2}$")
    sac: str
    gst_rate: float = 18
    lut: bool = True  # Letter of Undertaking filed, so exports are zero-rated
    city: str = ""  # city and PIN code are needed for e-invoicing
    pincode: str = Field(default="", pattern=r"^([1-9]\d{5})?$")


class EInvoiceConfig(BaseModel):
    """Report invoices to the GST portal through a provider. Its sign-in headers live in Secrets
    Manager (docs/aws/14-payments.md)."""

    base_url: str = Field(pattern=r"^https://")
    from_date: date  # invoices dated this day or later are reported; earlier ones never are


class PaymentsConfig(BaseModel):
    """Gateways to enable. Credentials live in Secrets Manager (docs/aws/14-payments.md), never here."""

    razorpay: bool = False
    stripe: bool = False
    seller: SellerConfig | None = None
    einvoice: EInvoiceConfig | None = None

    @model_validator(mode="after")
    def _einvoice_needs_the_seller(self) -> PaymentsConfig:
        if self.einvoice and not (self.seller and self.seller.city and self.seller.pincode):
            raise ValueError("payments.einvoice needs payments.seller with a city and PIN code")
        return self


class NotifyConfig(BaseModel):
    """Email through Amazon SES. DNS records are added at your registrar (docs/aws/15-email.md)."""

    enabled: bool = False
    domain: str = ""  # sending domain, e.g. example.com
    from_address: str = ""  # e.g. no-reply@example.com (must be on the domain)
    brand: str = "Your product"
    footer: str = ""  # postal address / company line shown in email footers

    @model_validator(mode="after")
    def _check(self) -> NotifyConfig:
        if self.enabled and not (self.domain and self.from_address.endswith("@" + self.domain)):
            raise ValueError("notify needs a domain and a from_address on that domain")
        return self


class GrowthConfig(BaseModel):
    """Bot protection for public forms. The site key is public; the secret lives in Secrets Manager."""

    captcha: Literal["none", "turnstile", "hcaptcha"] = "none"


class EdgeConfig(BaseModel):
    """Browser security policy for the site (not the API). None uses the strict default in edge.py."""

    csp: str | None = None


class UploadsConfig(BaseModel):
    """Customer file uploads straight to a private S3 bucket (docs/modules/product-ops.md)."""

    enabled: bool = False
    max_mb: int = Field(default=10, ge=1, le=5000)
    org_quota_mb: int = Field(default=1024, ge=1)


class AiConfig(BaseModel):
    """The AI gateway. Provider keys live in one Secrets Manager secret (docs/aws/16-ai-gateway.md);
    list here which of its fields to inject, named like the provider's environment variable."""

    provider_keys: list[str] = []  # e.g. ["GROQ_KEY", "OPENROUTER_KEY"]
    verify_free_only: bool = True  # the nightly probe only calls models known to be free
    credits_per_1k_in: float = Field(default=1.0, ge=0)
    credits_per_1k_out: float = Field(default=3.0, ge=0)
    default_rpm: int = Field(default=20, ge=1)


class VectorConfig(BaseModel):
    """Vector search (docs/aws/17-vector-search.md). ``pgvector`` costs nothing extra: it lives in the
    Postgres you already run. ``s3vectors`` adds a vector bucket for large or cold corpora."""

    mode: Literal["pgvector", "s3vectors", "opensearch"] = "pgvector"
    dims: int = Field(
        default=1024, ge=2, le=4000
    )  # fixed per database when the first migration runs
    embed_model: str = "text-embedding-3-small"
    max_chunks_per_org: int | None = Field(default=None, ge=1)
    # Search latency and the indexing queue in CloudWatch (namespace TSP/Vector), with alarms. Off by
    # default: three custom metrics and a send a minute cost about $2 a month.
    metrics: bool = False
    search_p95_alarm_ms: int = Field(default=2000, ge=1)  # alarm when p95 search latency is above
    ingest_queue_alarm_minutes: int = Field(
        default=30, ge=1
    )  # alarm when a document has waited this long to be indexed

    @field_validator("mode")
    @classmethod
    def _implemented(cls, v: str) -> str:
        if v == "opensearch":
            raise ValueError(
                "the opensearch vector backend is not implemented; use pgvector or s3vectors"
            )
        return v


class JobsConfig(BaseModel):
    """Job queue metrics (namespace TSP/Jobs) with alarms. Off by default: four custom metrics per
    queue cost about $1.20 a month for the default queue alone."""

    metrics: bool = False
    # Alarm when the default queue's oldest due job has waited this long. If it keeps firing while
    # the API runs jobs inline, move the worker to its own service (docs/modules/jobs-notify.md).
    queue_alarm_minutes: int = Field(default=15, ge=1)


class DrConfig(BaseModel):
    """Copies of the backups, customer uploads and invoices in a second region, for the day the
    primary region is lost (docs/aws/12-runbooks.md#lose-the-region). Off by default: you pay to
    move each copied GB between regions and to store it twice."""

    # A second region, e.g. ap-south-2 (Hyderabad), which keeps the data in India.
    region: str | None = Field(default=None, pattern=r"^[a-z]{2}(-[a-z]+)+-\d$")
    # Days a copy is kept in the second region: replaced or deleted Postgres backup files, uploads
    # and invoices, the data volume snapshots and the DynamoDB backups.
    retention_days: int = Field(default=35, ge=7)


class CrawlConfig(BaseModel):
    """Website ingestion (docs/modules/crawl.md). Fetching runs inside the API at no extra cost.
    ``render: fargate`` adds a browser worker for JavaScript pages: a Fargate Spot task that has no
    inbound access, no database access and an IAM role with no permissions."""

    enabled: bool = False
    render: Literal["none", "fargate"] = "none"
    idle_exit_minutes: int = Field(
        default=10, ge=1, le=120
    )  # the task exits when the queue is empty
    render_queue_alarm_minutes: int = Field(
        default=15, ge=5, le=240
    )  # alarm when a page has waited this long for the render worker
    max_render_tasks: int = Field(
        default=1, ge=1, le=10
    )  # the API starts a task when pages wait, up to this many at once

    @model_validator(mode="after")
    def _render_needs_crawl(self) -> CrawlConfig:
        if self.render != "none" and not self.enabled:
            raise ValueError("crawl.render needs crawl.enabled")
        return self


class TelemetryConfig(BaseModel):
    """Tracing and error tracking for the API (docs/aws/08-observability.md). Both are off by
    default, and while off they add nothing to the templates. Turning one on only adds environment
    variables (and a secret reference) to the API task: no collector container, no new AWS cost."""

    # OpenTelemetry traces over OTLP/HTTP to any backend that accepts them.
    tracing: bool = False
    otlp_endpoint: str | None = None  # the backend's OTLP/HTTP base URL
    # The backend wants an API key: read OTEL_EXPORTER_OTLP_HEADERS ("key=value,...") from the
    # field ``headers`` of the Secrets Manager secret /<prefix>/observability/otlp.
    otlp_headers_secret: bool = False
    # Share of new traces kept. Traces cost money at most backends; raise it while debugging.
    sample_ratio: float = Field(default=0.1, ge=0, le=1)
    # Errors to a Sentry-protocol tracker; the DSN is the field ``dsn`` of the Secrets Manager
    # secret /<prefix>/observability/error-tracker.
    error_tracker: bool = False

    @model_validator(mode="after")
    def _endpoint(self) -> TelemetryConfig:
        if self.tracing and not (self.otlp_endpoint or "").startswith("https://"):
            raise ValueError("telemetry.tracing needs otlp_endpoint, an https:// URL")
        return self


class GithubConfig(BaseModel):
    owner: str
    repo: str
    environment: str = "prod"
    branch: str = "master"  # the default branch; scheduled drills run from it


# Whole words of a variable name that mark it as a secret.
_SECRET_NAME = re.compile(r"(^|_)(SECRET|PASSWORD|CREDENTIALS|TOKEN|KEY|DSN|HEADERS|ACCOUNT)(_|$)")


def _env_name(field: str, name: str) -> None:
    if not re.fullmatch(r"[A-Z][A-Z0-9_]*", name):
        raise ValueError(f"{field}: {name!r} is not an environment variable name")


class EnvConfig(BaseModel):
    """A deployable environment (``prod`` today, ``dev`` later)."""

    name: str = Field(pattern=r"^[a-z][a-z0-9-]{1,15}$")
    account: str = Field(pattern=r"^\d{12}$")
    region: str = "ap-south-1"
    # CloudFront certificates and the frontend bucket must be in us-east-1.
    edge_region: str = "us-east-1"
    domain: DomainConfig
    compute: ComputeConfig = ComputeConfig()
    database: DatabaseConfig = DatabaseConfig()
    cache: CacheConfig = CacheConfig()
    auth: AuthConfig = AuthConfig()
    worker: WorkerConfig = WorkerConfig()
    admin: AdminConfig = AdminConfig()
    payments: PaymentsConfig = PaymentsConfig()
    notify: NotifyConfig = NotifyConfig()
    growth: GrowthConfig = GrowthConfig()
    uploads: UploadsConfig = UploadsConfig()
    vector: VectorConfig = VectorConfig()
    crawl: CrawlConfig = CrawlConfig()
    jobs: JobsConfig = JobsConfig()
    dr: DrConfig = DrConfig()
    ai: AiConfig = AiConfig()
    edge: EdgeConfig = EdgeConfig()
    telemetry: TelemetryConfig = TelemetryConfig()
    github: GithubConfig
    alarm_email: str
    budget_usd: float = Field(default=50, gt=0)
    # Image tag the API task runs; CI passes the commit SHA.
    image_tag: str = "bootstrap"
    postgres_image_tag: str = "bootstrap"
    # Sent by CloudFront and required by the app: defense in depth beside the prefix-list SG.
    origin_verify_secret: str = Field(min_length=24, repr=False)
    cloudfront_price_class: Literal["100", "200", "All"] = "200"
    # A WAF web ACL already set up for the distribution, such as the one a CloudFront flat-rate plan
    # requires. Without it here the next deploy tries to take it off (docs/aws/03-edge-and-domain.md).
    cloudfront_web_acl_arn: str = ""
    # CloudWatch log retention. 14 days is the cheap default; Indian CERT-In directions expect
    # security-relevant logs for a rolling 180 days (docs/aws/08-observability.md, verify).
    log_retention_days: int = 14
    # One CloudWatch dashboard, <prefix>-overview (docs/aws/08-observability.md#dashboard). The first
    # three dashboards in an account are free; its log queries scan the API log when someone views it.
    dashboard: bool = True
    # Product settings for the API and worker containers, as environment variables: CMS_PUBLIC_ORG,
    # SITE_LANGUAGES and the others in docs/settings.md. Never secrets (they would be readable in the
    # CloudFormation template), and never a name the stack sets itself.
    app_env: dict[str, str] = Field(default_factory=dict)
    # Product secrets for the same containers, such as PAYWALL_SECRET: each name is a field of the
    # Secrets Manager secret /<prefix>/app, created by hand (docs/aws/02-compute.md).
    app_secrets: list[str] = Field(default_factory=list)

    @field_validator("cloudfront_web_acl_arn")
    @classmethod
    def _global_web_acl(cls, v: str) -> str:
        if v and not re.fullmatch(r"arn:aws:wafv2:us-east-1:\d{12}:global/webacl/[\w-]+/[\w-]+", v):
            raise ValueError(
                "cloudfront_web_acl_arn must be the ARN of a CloudFront (global) WAFv2 web ACL"
            )
        return v

    @field_validator("app_env")
    @classmethod
    def _plain_settings(cls, v: dict[str, str]) -> dict[str, str]:
        for name in v:
            _env_name("app_env", name)
            if _SECRET_NAME.search(name):
                raise ValueError(f"app_env: {name} looks like a secret; list it in app_secrets")
        return v

    @field_validator("app_secrets")
    @classmethod
    def _secret_settings(cls, v: list[str]) -> list[str]:
        for name in v:
            _env_name("app_secrets", name)
        if len(set(v)) != len(v):
            raise ValueError("app_secrets lists a name twice")
        return v

    @model_validator(mode="after")
    def _named_once(self) -> EnvConfig:
        if both := sorted(set(self.app_env) & set(self.app_secrets)):
            raise ValueError(f"app_env and app_secrets both set {', '.join(both)}")
        return self

    @field_validator("log_retention_days")
    @classmethod
    def _retention(cls, v: int) -> int:
        from .compute import _RETENTION

        allowed = set(_RETENTION)
        if v not in allowed:
            raise ValueError(f"log_retention_days must be one of {sorted(allowed)}")
        return v

    @field_validator("alarm_email")
    @classmethod
    def _email(cls, v: str) -> str:
        if "@" not in v:
            raise ValueError("alarm_email must be an email address")
        return v

    @model_validator(mode="after")
    def _dr_elsewhere(self) -> EnvConfig:
        if self.dr.region == self.region:
            raise ValueError(
                "dr.region must differ from region: a copy in the same region is no copy"
            )
        return self

    @model_validator(mode="after")
    def _fits_host(self) -> EnvConfig:
        """Every container on the host has a hard memory limit. If they add up to more than the
        instance has, ECS cannot place them all and a service never starts."""
        total = INSTANCE_MEMORY_MIB.get(self.compute.instance_type)
        if total is None:
            return self
        need = self.host_memory_mib()
        room = total - HOST_RESERVED_MIB
        if need > room:
            raise ValueError(
                f"containers on the host need {need} MiB but a {self.compute.instance_type} leaves"
                f" {room} MiB for them: lower compute.api_memory_mib, database.memory_mib,"
                " cache.memory_mib or worker.memory_mib, or pick a bigger instance"
            )
        return self

    def host_memory_mib(self) -> int:
        """Memory limits of the containers that run on the host, added up."""
        need = self.compute.api_memory_mib
        if self.database.mode == "host" or self.database.keep_host_container:
            need += self.database.memory_mib + BACKUP_SIDECAR_MIB
        if self.cache.mode == "host":
            need += self.cache.memory_mib
        if self.worker.enabled:
            need += self.worker.memory_mib
        return need

    @property
    def prefix(self) -> str:
        """Name prefix for every resource of this environment."""
        return f"tsp-{self.name}"
