"""Dev environment: a smaller copy of prod in its own AWS account (docs/aws/11-multi-env.md).

Values marked CHANGE are yours to set; secrets come from the environment. Nothing here is
deployed until the dev account exists and a workflow deploys ``dev/*``.
"""

import os

from tsp.infra import (
    CacheConfig,
    ComputeConfig,
    DatabaseConfig,
    DomainConfig,
    EnvConfig,
    GithubConfig,
)

# Stands in for the dev account at synth time. Never the same as prod's placeholder, so the two
# stages never look like one account.
PLACEHOLDER_ACCOUNT = "111111111111"


def dev() -> EnvConfig:
    return EnvConfig(
        name="dev",
        account=os.environ.get("TSP_DEV_ACCOUNT", PLACEHOLDER_ACCOUNT),
        domain=DomainConfig(app="dev.example.com", auth="auth.dev.example.com"),  # CHANGE
        # Its own GitHub environment, so the deploy role here trusts dev jobs only.
        github=GithubConfig(
            owner="your-org", repo="TheStartupProject", environment="dev"
        ),  # CHANGE
        alarm_email="alerts@example.com",  # CHANGE
        budget_usd=25,
        log_retention_days=14,  # test data only, so the cheap default
        # 1 GiB host. The memory limits below add up to what a t4g.micro leaves for containers
        # (EnvConfig checks this): API 320, Postgres 256 + backup 128, Valkey 64.
        compute=ComputeConfig(instance_type="t4g.micro", data_volume_gb=10, api_memory_mib=320),
        database=DatabaseConfig(
            mode="host", memory_mib=256, full_backup_retention=1, snapshot_retention=3
        ),
        cache=CacheConfig(memory_mib=64, maxmemory_mb=32),
        cloudfront_price_class="100",
        image_tag=os.environ.get("TSP_DEV_IMAGE_TAG", "bootstrap"),
        postgres_image_tag=os.environ.get("TSP_DEV_PG_IMAGE_TAG", "bootstrap"),
        # Its own secret, never prod's (openssl rand -hex 24). The placeholder is for synth only.
        origin_verify_secret=os.environ.get(
            "TSP_DEV_ORIGIN_VERIFY", "synth-only-placeholder-secret-value"
        ),
    )
