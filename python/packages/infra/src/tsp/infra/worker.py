"""The sample worker (python/apps/worker) as a second service on the host, on the API's database."""

from __future__ import annotations

from collections.abc import Mapping

import aws_cdk as cdk
import aws_cdk.aws_ecr as ecr
import aws_cdk.aws_ecs as ecs
import aws_cdk.aws_iam as iam
import aws_cdk.aws_s3 as s3
from constructs import Construct

from .compute import AppService, Host
from .config import EnvConfig

# Libraries only the worker uses. The API creates their tables when it migrates.
WORKER_MODULES = ("tsp.sources", "tsp.trends", "tsp.graph")


class Worker(Construct):
    """``tsp-worker run`` with a private bucket for sitemaps, share cards, reports and raw source
    files. No port and no inbound access; it connects as the API's ordinary database role."""

    def __init__(
        self,
        scope: Construct,
        id: str,
        *,
        config: EnvConfig,
        host: Host,
        repository: ecr.IRepository,
        environment: Mapping[str, str],
        secrets: Mapping[str, ecs.Secret],
    ) -> None:
        super().__init__(scope, id)
        w = config.worker
        self.bucket = s3.Bucket(
            self,
            "Bucket",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            encryption=s3.BucketEncryption.S3_MANAGED,
            enforce_ssl=True,
            removal_policy=cdk.RemovalPolicy.RETAIN,
        )
        own = {
            "WORKER_ORG_ID": w.org_id,
            "SITE_URL": f"https://{config.domain.app}",
            "SITE_NAME": config.notify.brand,
            "TSP_WORKER_BUCKET": self.bucket.bucket_name,
            "TSP_SOURCES_BUCKET": self.bucket.bucket_name,
        }
        if taken := sorted(set(own) & (set(environment) | set(secrets))):
            raise ValueError(
                f"app_env and app_secrets cannot set {', '.join(taken)} for the worker"
            )
        self.service = AppService(
            self,
            "Service",
            host=host,
            name=f"{config.prefix}-worker",
            image=ecs.ContainerImage.from_ecr_repository(repository, config.image_tag),
            port=None,
            cpu=w.cpu,
            memory_mib=w.memory_mib,
            command=["tsp-worker", "run"],
            desired_count=w.desired_count,
            environment={**environment, **own},
            secrets=secrets,
        )
        role = self.service.task_definition.task_role
        role.add_to_principal_policy(
            iam.PolicyStatement(
                actions=["s3:PutObject", "s3:GetObject"],
                resources=[self.bucket.arn_for_objects("*")],
            )
        )
        # Without this, asking whether a share card exists answers "denied" instead of "absent".
        role.add_to_principal_policy(
            iam.PolicyStatement(actions=["s3:ListBucket"], resources=[self.bucket.bucket_arn])
        )
