"""Stacks of one environment. ``AppStage`` is the unit you add once per environment."""

from __future__ import annotations

from typing import cast

import aws_cdk as cdk
import aws_cdk.aws_certificatemanager as acm
import aws_cdk.aws_ecr as ecr
import aws_cdk.aws_ecs as ecs
import aws_cdk.aws_iam as iam
import aws_cdk.aws_secretsmanager as secretsmanager
from constructs import Construct

from .auth import AdminPool, UserPool
from .billing import Billing
from .cache import Cache
from .compute import AppService, Host
from .config import EnvConfig
from .database import Postgres
from .dr import DrCopies
from .edge import Site
from .exports import Exports
from .github_oidc import GithubOidc
from .growth import Growth
from .mail import Mail
from .nag import acknowledge_known
from .network import Network
from .nosql import Store
from .observability import Alarms, EdgeAlarms, Telemetry
from .product import AiGateway, Crawl, Uploads, Vector
from .worker import WORKER_MODULES, Worker

# Feature flags the constructs rely on; a plain ``cdk.App()`` would silently use legacy behavior.
APP_CONTEXT = {
    "@aws-cdk/aws-autoscaling:generateLaunchTemplateInsteadOfLaunchConfig": True,
}


def _add_app_settings(
    config: EnvConfig,
    app_secrets: dict[str, ecs.Secret],
    environment: dict[str, str],
    secrets: dict[str, ecs.Secret],
) -> None:
    """Add ``app_env`` and ``app_secrets`` to one container's settings. A name the stack already
    sets is refused: replacing DATABASE settings or the origin secret would break the deploy."""
    if taken := sorted(
        (set(config.app_env) | set(app_secrets)) & (set(environment) | set(secrets))
    ):
        raise ValueError(
            f"app_env and app_secrets cannot replace what the stack sets: {', '.join(taken)}"
        )
    environment.update(config.app_env)
    secrets.update(app_secrets)


def new_app() -> cdk.App:
    return cdk.App(context=APP_CONTEXT)


class OidcStack(cdk.Stack):
    def __init__(self, scope: Construct, id: str, *, config: EnvConfig, **kw) -> None:
        super().__init__(scope, id, **kw)
        self.oidc = GithubOidc(self, "GithubOidc", env=config)


class RegistryStack(cdk.Stack):
    """Container registries. Deployed first so CI can push images before any service needs them."""

    def __init__(self, scope: Construct, id: str, *, config: EnvConfig, **kw) -> None:
        super().__init__(scope, id, **kw)

        def repo(name: str) -> ecr.Repository:
            return ecr.Repository(
                self,
                f"{name.title()}Repo",
                repository_name=f"{config.prefix}-{name}",
                image_scan_on_push=True,
                image_tag_mutability=ecr.TagMutability.IMMUTABLE,
                removal_policy=cdk.RemovalPolicy.RETAIN,
                lifecycle_rules=[
                    ecr.LifecycleRule(
                        max_image_count=20,
                        rule_priority=2,
                        tag_status=ecr.TagStatus.TAGGED,
                        tag_pattern_list=["*"],
                    ),
                    ecr.LifecycleRule(
                        max_image_age=cdk.Duration.days(7),
                        rule_priority=1,
                        tag_status=ecr.TagStatus.UNTAGGED,
                    ),
                ],
            )

        self.api = repo("api")
        self.postgres = repo("postgres")
        self.crawl_render = repo("crawl-render") if config.crawl.render == "fargate" else None
        self.worker = repo("worker") if config.worker.enabled else None
        cdk.CfnOutput(self, "ApiRepositoryUri", value=self.api.repository_uri)
        cdk.CfnOutput(self, "PostgresRepositoryUri", value=self.postgres.repository_uri)
        if self.worker:
            cdk.CfnOutput(self, "WorkerRepositoryUri", value=self.worker.repository_uri)


class AuthCertStack(cdk.Stack):
    """Certificate for the Cognito custom domain. Cognito requires it in us-east-1."""

    def __init__(self, scope: Construct, id: str, *, config: EnvConfig, **kw) -> None:
        super().__init__(scope, id, **kw)
        assert config.domain.auth
        self.certificate = acm.Certificate(
            self,
            "Cert",
            domain_name=config.domain.auth,
            validation=acm.CertificateValidation.from_dns(),
        )


class DrStack(cdk.Stack):
    """The second region's copies of the backups (docs/aws/12-runbooks.md#lose-the-region)."""

    def __init__(self, scope: Construct, id: str, *, config: EnvConfig, **kw) -> None:
        super().__init__(scope, id, **kw)
        self.copies = DrCopies(self, "Copies", config=config)
        cdk.CfnOutput(self, "DrBucket", value=self.copies.bucket.bucket_name)
        cdk.CfnOutput(self, "DrVault", value=self.copies.vault.backup_vault_name)
        if self.copies.uploads:
            cdk.CfnOutput(self, "DrUploadsBucket", value=self.copies.uploads.bucket_name)
        if self.copies.invoices:
            cdk.CfnOutput(self, "DrInvoicesBucket", value=self.copies.invoices.bucket_name)


class BackendStack(cdk.Stack):
    """Region-local request path: network, host, database, cache, NoSQL, auth, alarms."""

    def __init__(
        self,
        scope: Construct,
        id: str,
        *,
        config: EnvConfig,
        registry: RegistryStack,
        auth_certificate: acm.ICertificate | None = None,
        **kw,
    ) -> None:
        super().__init__(scope, id, **kw)
        cfg = config.compute
        self.network = Network(
            self, "Network", availability_zones=[f"{config.region}a", f"{config.region}b"]
        )
        self.host = Host(self, "Host", env=config, vpc=self.network.vpc)

        self.postgres = Postgres(
            self,
            "Postgres",
            config=config,
            host=self.host,
            vpc=self.network.vpc,
            repository=registry.postgres,
        )
        self.cache = Cache(self, "Cache", config=config, host=self.host, vpc=self.network.vpc)
        self.store = Store(self, "Store", config=config)
        self.auth = UserPool(self, "Auth", config=config, certificate=auth_certificate)
        self.exports = Exports(self, "Exports", config=config)
        self.billing = (
            Billing(self, "Billing", config=config)
            if (config.payments.razorpay or config.payments.stripe)
            else None
        )
        self.uploads = Uploads(self, "Uploads", config=config) if config.uploads.enabled else None
        self.ai = AiGateway(self, "Ai", config=config)
        self.vector = Vector(self, "Vector", config=config)
        self.crawl = (
            Crawl(
                self,
                "Crawl",
                config=config,
                host=self.host,
                vpc=self.network.vpc,
                repository=registry.crawl_render,
            )
            if config.crawl.enabled
            else None
        )
        self.growth = Growth(self, "Growth", config=config)
        self.mail = Mail(self, "Mail", config=config) if config.notify.enabled else None
        self.admin_pool = AdminPool(self, "Staff", config=config) if config.admin.enabled else None

        environment = {
            "TSP_ENV": config.name,
            "TSP_ORIGIN_VERIFY": config.origin_verify_secret,
            "TSP_PORT": str(cfg.container_port),
            # Proxies that append to X-Forwarded-For: CloudFront, plus the load balancer at stage 2.
            "TSP_TRUSTED_PROXY_HOPS": "2" if cfg.load_balancer else "1",
            "AWS_REGION": config.region,
            "TSP_MIGRATE_ON_START": "1",  # schema first, under an advisory lock; failure rolls back
            "DYNAMODB_TABLE": self.store.table.table_name,
            "EXPORT_BUCKET": self.exports.bucket.bucket_name,
            "COGNITO_USER_POOL_ID": self.auth.pool.user_pool_id,
            "AUTH_ISSUER": self.auth.issuer,
            "AUTH_CLIENT_IDS": self.auth.client_ids,
            **self.postgres.env,
        }
        if self.cache.url:
            environment["CACHE_URL"] = self.cache.url
        if config.auth.sso:
            environment["TSP_SSO_FEDERATION"] = "1"
        if config.worker.enabled:
            environment["TSP_MIGRATE_EXTRA_MODULES"] = ",".join(WORKER_MODULES)
        secrets = dict(self.postgres.secrets)
        environment.update(self.ai.environment)
        environment.update(self.vector.environment)
        if config.jobs.metrics:
            environment["JOBS_METRICS"] = "cloudwatch"
        if self.crawl:
            environment.update(self.crawl.environment)
            secrets.update(self.crawl.secrets)
        secrets.update(self.ai.secrets)
        if self.uploads:
            environment.update(self.uploads.environment)
        environment.update(self.growth.environment)
        secrets.update(self.growth.secrets)
        if self.mail:
            environment.update(self.mail.environment)
            secrets.update(self.mail.secrets)
        if self.billing:
            environment.update(self.billing.environment)
            secrets.update(self.billing.secrets)
        telemetry: Telemetry | None = None
        if config.telemetry.tracing or config.telemetry.error_tracker:
            telemetry = Telemetry(self, "Telemetry", config=config)
            environment.update(telemetry.environment)
            secrets.update(telemetry.secrets)
        if self.admin_pool:
            environment.update(
                ADMIN_ISSUER=self.admin_pool.issuer,
                ADMIN_CLIENT_ID=self.admin_pool.client.user_pool_client_id,
                ADMIN_DOMAIN=self.admin_pool.domain_url,
                ADMIN_EXTERNAL_URL=self.admin_pool.external_url,
                ADMIN_ALLOWED_CIDRS=",".join(config.admin.allowed_cidrs),
            )
            secrets["ADMIN_CLIENT_SECRET"] = ecs.Secret.from_secrets_manager(
                self.admin_pool.client_secret
            )

        app_secrets: dict[str, ecs.Secret] = {}
        if config.app_secrets:
            # Created by hand so the values never pass through CloudFormation.
            sec = secretsmanager.Secret.from_secret_name_v2(
                self, "AppSecrets", f"/{config.prefix}/app"
            )
            app_secrets = {n: ecs.Secret.from_secrets_manager(sec, n) for n in config.app_secrets}
        _add_app_settings(config, app_secrets, environment, secrets)

        self.api = AppService(
            self,
            "Api",
            host=self.host,
            name=f"{config.prefix}-api",
            image=ecs.ContainerImage.from_ecr_repository(registry.api, config.image_tag),
            port=cfg.container_port,
            cpu=cfg.api_cpu,
            memory_mib=cfg.api_memory_mib,
            environment=environment,
            secrets=secrets,
            health_check=[
                f"python -c \"import urllib.request as u; u.urlopen('http://127.0.0.1:{cfg.container_port}/api/health', timeout=3)\""
            ],
        )
        self.store.table.grant_read_write_data(self.api.task_definition.task_role)
        self.exports.grant(self.api.task_definition.task_role)
        if self.billing:
            self.billing.grant(self.api.task_definition.task_role)
        if self.mail:
            self.mail.grant(self.api.task_definition.task_role)
        self.vector.grant(self.api.task_definition.task_role)
        in_app = {*config.app_env, *config.app_secrets}
        if "BEDROCK_KEY" in in_app | set(config.ai.provider_keys):
            self.ai.grant_bedrock(self.api.task_definition.task_role)
        if config.jobs.metrics:
            self.api.task_definition.task_role.add_to_principal_policy(
                iam.PolicyStatement(
                    actions=["cloudwatch:PutMetricData"],
                    resources=["*"],  # no resource ARN; the condition limits the namespace
                    conditions={"StringEquals": {"cloudwatch:namespace": "TSP/Jobs"}},
                )
            )
        if self.crawl:
            self.crawl.grant(self.api.task_definition.task_role)
        if self.uploads:
            self.uploads.grant(self.api.task_definition.task_role)
        # Account deletion and the staff console: end sessions, disable, re-enable and delete users
        # of this pool only.
        self.api.task_definition.task_role.add_to_principal_policy(
            iam.PolicyStatement(
                actions=[
                    "cognito-idp:ListUsers",
                    "cognito-idp:AdminUserGlobalSignOut",
                    "cognito-idp:AdminDisableUser",
                    "cognito-idp:AdminEnableUser",
                    "cognito-idp:AdminDeleteUser",
                ],
                resources=[self.auth.pool.user_pool_arn],
            )
        )
        if config.auth.sso:
            # Organizations' single sign-on: their identity providers, offered on this pool's
            # app clients only while switched on (tsp.accounts.federation).
            self.api.task_definition.task_role.add_to_principal_policy(
                iam.PolicyStatement(
                    actions=[
                        "cognito-idp:CreateIdentityProvider",
                        "cognito-idp:DescribeIdentityProvider",
                        "cognito-idp:UpdateIdentityProvider",
                        "cognito-idp:DeleteIdentityProvider",
                        "cognito-idp:DescribeUserPoolClient",
                        "cognito-idp:UpdateUserPoolClient",
                    ],
                    resources=[self.auth.pool.user_pool_arn],
                )
            )

        self.worker: Worker | None = None
        if config.worker.enabled:
            assert registry.worker
            self.worker = self._add_worker(config, registry.worker, telemetry, app_secrets)

        self.alarms = Alarms(
            self,
            "Alarms",
            config=config,
            asg_name=self.host.asg.auto_scaling_group_name,
        )
        backup_alarm = self.postgres.backup_age_alarm(config, self.alarms.topic)
        if config.dashboard:
            self.alarms.add_dashboard(
                config,
                asg_name=self.host.asg.auto_scaling_group_name,
                api_log_group=self.api.log_group,
                extra_alarms=[backup_alarm],
                backups=backup_alarm is not None,
            )

        cdk.CfnOutput(self, "ClusterName", value=self.host.cluster.cluster_name)
        cdk.CfnOutput(self, "HostPublicDns", value=self.host.public_dns)
        cdk.CfnOutput(self, "ApiServiceName", value=f"{config.prefix}-api")
        cdk.CfnOutput(self, "UserPoolId", value=self.auth.pool.user_pool_id)
        cdk.CfnOutput(self, "UserPoolIssuer", value=self.auth.issuer)
        cdk.CfnOutput(self, "UserPoolClientIds", value=self.auth.client_ids)
        cdk.CfnOutput(self, "UserPoolWebClientId", value=self.auth.web.user_pool_client_id)
        cdk.CfnOutput(self, "UserPoolMobileClientId", value=self.auth.mobile.user_pool_client_id)
        cdk.CfnOutput(self, "HostedLoginUrl", value=self.auth.hosted_login_url)
        if self.admin_pool:
            cdk.CfnOutput(self, "StaffPoolId", value=self.admin_pool.pool.user_pool_id)
            cdk.CfnOutput(
                self, "StaffConsoleUrl", value=f"{self.admin_pool.external_url}/api/admin/"
            )
        cdk.CfnOutput(self, "DynamoTable", value=self.store.table.table_name)
        cdk.CfnOutput(self, "DataVolumeId", value=self.host.data_volume.volume_id)
        if self.postgres.backup_bucket:
            cdk.CfnOutput(self, "BackupBucket", value=self.postgres.backup_bucket.bucket_name)

    def _add_worker(
        self,
        config: EnvConfig,
        repository: ecr.IRepository,
        telemetry: Telemetry | None,
        app_secrets: dict[str, ecs.Secret],
    ) -> Worker:
        environment = {
            "TSP_ENV": config.name,
            "AWS_REGION": config.region,
            **self.postgres.env,
        }
        # The app role's login only: the worker never migrates, so it never gets the owner's.
        secrets = {
            k: v for k, v in self.postgres.secrets.items() if not k.startswith("DB_MIGRATE_")
        }
        if self.cache.url:
            environment["CACHE_URL"] = self.cache.url
        if self.mail:
            # The same sender and unsubscribe key as the API: both deliver queued email.
            environment.update(self.mail.environment)
            del environment["SES_EVENTS_QUEUE_URL"]  # bounces are the API's to read
            secrets.update(self.mail.secrets)
        if telemetry:
            environment.update(telemetry.environment)
            secrets.update(telemetry.secrets)
        _add_app_settings(config, app_secrets, environment, secrets)
        worker = Worker(
            self,
            "Worker",
            config=config,
            host=self.host,
            repository=repository,
            environment=environment,
            secrets=secrets,
        )
        if self.mail:
            self.mail.grant_send(worker.service.task_definition.task_role)
        if "BEDROCK_KEY" in {*config.app_env, *config.app_secrets}:  # not the gateway's keys
            self.ai.grant_bedrock(worker.service.task_definition.task_role)
        # The API creates the worker's tables when it starts, so it goes first.
        worker.service.service.node.add_dependency(self.api.service)
        return worker


class EdgeStack(cdk.Stack):
    """Global edge: certificate, frontend bucket, CloudFront. Must live in us-east-1."""

    def __init__(
        self, scope: Construct, id: str, *, config: EnvConfig, api_origin_domain: str, **kw
    ) -> None:
        super().__init__(scope, id, **kw)
        self.site = Site(self, "Site", env=config, api_origin_domain=api_origin_domain)
        EdgeAlarms(
            self, "Alarms", config=config, distribution_id=self.site.distribution.distribution_id
        )


class AppStage(cdk.Stage):
    """Everything for one environment. Instantiate once per environment/account."""

    def __init__(self, scope: Construct, id: str, *, config: EnvConfig) -> None:
        env_primary = cdk.Environment(account=config.account, region=config.region)
        env_edge = cdk.Environment(account=config.account, region=config.edge_region)
        super().__init__(scope, id, env=env_primary)

        self.oidc = OidcStack(self, f"{config.prefix}-oidc", config=config, env=env_primary)
        self.registry = RegistryStack(
            self, f"{config.prefix}-registry", config=config, env=env_primary
        )
        auth_cert = None
        if config.auth.custom_domain and config.domain.auth:
            self.auth_cert = AuthCertStack(
                self,
                f"{config.prefix}-auth-cert",
                config=config,
                env=env_edge,
                cross_region_references=True,
            )
            auth_cert = self.auth_cert.certificate
        self.dr: DrStack | None = None
        if config.dr.region:
            self.dr = DrStack(
                self,
                f"{config.prefix}-dr",
                config=config,
                env=cdk.Environment(account=config.account, region=config.dr.region),
                termination_protection=True,
            )
        self.backend = BackendStack(
            self,
            f"{config.prefix}-backend",
            config=config,
            registry=self.registry,
            auth_certificate=auth_cert,
            env=env_primary,
            cross_region_references=True,
            termination_protection=True,
        )
        self.edge = EdgeStack(
            self,
            f"{config.prefix}-edge",
            config=config,
            api_origin_domain=self.backend.host.public_dns,
            env=env_edge,
            cross_region_references=True,
            termination_protection=True,
        )
        self.edge.add_stack_dependency(self.backend)
        if self.dr:
            # The backend copies into the second region's bucket and vault by name.
            self.backend.add_stack_dependency(self.dr)

        asg = cast(cdk.CfnElement, self.backend.host.asg.node.default_child)
        bucket_ids = [
            self.backend.get_logical_id(cast(cdk.CfnElement, b.node.default_child))
            for b in (
                self.backend.postgres.backup_bucket,
                self.backend.exports.bucket,
                self.backend.billing.invoices if self.backend.billing else None,
                self.backend.uploads.bucket if self.backend.uploads else None,
                self.backend.worker.bucket if self.backend.worker else None,
            )
            if b is not None
        ]
        vector_ids = (
            [
                self.backend.get_logical_id(
                    cast(
                        cdk.CfnElement,
                        self.backend.vector.bucket.node.default_child or self.backend.vector.bucket,
                    )
                )
            ]
            if self.backend.vector.bucket
            else []
        )
        acknowledge_known(self, config, self.backend.get_logical_id(asg), bucket_ids, vector_ids)
