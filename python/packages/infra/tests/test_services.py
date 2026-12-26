"""Database, cache, NoSQL, auth and alarms: stage 0 defaults and every scaling mode."""

import json

import pytest
from aws_cdk.assertions import Match, Template
from test_stacks import make_config
from tsp.infra import (
    AppStage,
    AuthConfig,
    CacheConfig,
    ComputeConfig,
    DatabaseConfig,
    NotifyConfig,
    WorkerConfig,
    enable_checks,
    new_app,
)


def stage(**overrides) -> AppStage:
    return AppStage(new_app(), "t", config=make_config(**overrides))


def backend(**overrides) -> Template:
    return Template.from_stack(stage(**overrides).backend)


def services(t: Template) -> dict[str, dict]:
    return {
        r["Properties"]["ServiceName"]: r["Properties"]
        for r in t.find_resources("AWS::ECS::Service").values()
    }


# -- stage 0 ---------------------------------------------------------------------------------


def test_default_runs_api_postgres_valkey_on_the_host():
    assert set(services(backend())) == {"tsp-prod-api", "tsp-prod-postgres", "tsp-prod-valkey"}


def worker_env(**overrides) -> AppStage:
    compute = ComputeConfig(instance_type="t4g.medium")
    return stage(compute=compute, worker=WorkerConfig(enabled=True), **overrides)


def container(t: Template, family: str) -> dict:
    """The one container of the service whose log stream prefix is ``family``."""
    for task in t.find_resources("AWS::ECS::TaskDefinition").values():
        c = task["Properties"]["ContainerDefinitions"][0]
        if c.get("LogConfiguration", {}).get("Options", {}).get("awslogs-stream-prefix") == family:
            return c
    raise AssertionError(family)


def test_the_worker_is_off_by_default():
    s = stage()
    assert s.backend.worker is None and s.registry.worker is None
    api = container(Template.from_stack(s.backend), "tsp-prod-api")
    assert "TSP_MIGRATE_EXTRA_MODULES" not in {e["Name"] for e in api["Environment"]}


def test_the_worker_runs_beside_the_api_as_the_app_role():
    s = worker_env(notify=NotifyConfig(enabled=True, domain="e.com", from_address="no@e.com"))
    Template.from_stack(s.registry).has_resource_properties(
        "AWS::ECR::Repository", {"RepositoryName": "tsp-prod-worker"}
    )
    t = Template.from_stack(s.backend)
    assert services(t)["tsp-prod-worker"]["DesiredCount"] == 1
    worker = container(t, "tsp-prod-worker")
    assert worker["Command"] == ["tsp-worker", "run"] and "PortMappings" not in worker
    env = {e["Name"] for e in worker["Environment"]}
    assert {"DB_HOST", "CACHE_URL", "SES_FROM", "TSP_WORKER_BUCKET", "WORKER_ORG_ID"} <= env
    assert "SES_EVENTS_QUEUE_URL" not in env and "TSP_ORIGIN_VERIFY" not in env
    secrets = {e["Name"] for e in worker["Secrets"]}
    assert {"DB_USER", "DB_PASSWORD", "NOTIFY_SECRET"} <= secrets
    assert not {n for n in secrets if n.startswith("DB_MIGRATE_")}
    api = {e["Name"]: e["Value"] for e in container(t, "tsp-prod-api")["Environment"]}
    assert api["TSP_MIGRATE_EXTRA_MODULES"] == "tsp.sources,tsp.trends,tsp.graph"


def test_the_worker_can_be_stopped_without_forgetting_its_tables():
    compute = ComputeConfig(instance_type="t4g.medium")
    t = backend(compute=compute, worker=WorkerConfig(enabled=True, desired_count=0))
    assert services(t)["tsp-prod-worker"]["DesiredCount"] == 0
    api = container(t, "tsp-prod-api")
    assert "TSP_MIGRATE_EXTRA_MODULES" in {e["Name"] for e in api["Environment"]}


def test_the_worker_does_not_fit_beside_everything_on_the_default_instance():
    with pytest.raises(ValueError, match="worker.memory_mib"):
        make_config(worker=WorkerConfig(enabled=True))


def test_aws_solutions_checks_pass_with_the_worker():
    app = new_app()
    compute = ComputeConfig(instance_type="t4g.medium")
    notify = NotifyConfig(enabled=True, domain="e.com", from_address="no@e.com")
    config = make_config(compute=compute, worker=WorkerConfig(enabled=True), notify=notify)
    AppStage(app, "t", config=config)
    enable_checks(app)
    app.synth()


def test_postgres_never_overlaps_during_deploy():
    pg = services(backend())["tsp-prod-postgres"]["DeploymentConfiguration"]
    assert pg["MinimumHealthyPercent"] == 0 and pg["MaximumPercent"] == 100


def test_postgres_listens_on_loopback_only_and_archives_wal():
    t = backend()
    blob = json.dumps(t.to_json())
    assert "listen_addresses=127.0.0.1" in blob
    assert "archive_command=pgbackrest archive-push %p" in blob
    assert "/data/postgres" in blob and "/var/lib/postgresql/data" in blob


def test_backup_sidecar_shares_the_data_volumes():
    t = backend()
    pg = next(
        r
        for r in t.find_resources("AWS::ECS::TaskDefinition").values()
        if any(c["Name"] == "backup" for c in r["Properties"]["ContainerDefinitions"])
    )["Properties"]
    backup = next(c for c in pg["ContainerDefinitions"] if c["Name"] == "backup")
    assert backup["User"] == "postgres" and backup["Essential"] is False
    assert {m["ContainerPath"] for m in backup["MountPoints"]} == {
        "/var/lib/postgresql/data",
        "/var/run/postgresql",
    }


def test_backup_sidecar_signs_in_as_the_database_owner():
    """The sidecar runs as the OS user "postgres", which is not a role in the database."""
    containers = {
        c["Name"]: {s["Name"]: s["ValueFrom"] for s in c.get("Secrets", [])}
        for r in backend().find_resources("AWS::ECS::TaskDefinition").values()
        for c in r["Properties"]["ContainerDefinitions"]
        if any(x["Name"] == "backup" for x in r["Properties"]["ContainerDefinitions"])
    }
    assert containers["backup"]["PGBACKREST_PG1_USER"] == containers["main"]["POSTGRES_USER"]


def test_backup_bucket_is_private_versioned_retained():
    t = backend()
    t.has_resource(
        "AWS::S3::Bucket",
        {
            "DeletionPolicy": "Retain",
            "Properties": {
                "VersioningConfiguration": {"Status": "Enabled"},
                "PublicAccessBlockConfiguration": Match.object_like({"BlockPublicAcls": True}),
            },
        },
    )


def test_daily_ebs_snapshots_target_the_data_volume():
    t = backend()
    t.has_resource_properties(
        "AWS::DLM::LifecyclePolicy",
        {
            "PolicyDetails": Match.object_like(
                {"TargetTags": [{"Key": "tsp:snapshot", "Value": "daily"}]}
            )
        },
    )
    t.has_resource_properties(
        "AWS::EC2::Volume", {"Tags": Match.array_with([{"Key": "tsp:snapshot", "Value": "daily"}])}
    )


def test_db_credentials_come_from_secrets_manager_not_plaintext():
    api = next(
        r["Properties"]["ContainerDefinitions"][0]
        for r in backend().find_resources("AWS::ECS::TaskDefinition").values()
        if r["Properties"]["ContainerDefinitions"][0]["Name"] == "main"
        and any(
            e["Name"] == "DB_HOST"
            for e in r["Properties"]["ContainerDefinitions"][0].get("Environment", [])
        )
    )
    assert {"DB_USER", "DB_PASSWORD"} <= {s["Name"] for s in api["Secrets"]}
    assert "DB_PASSWORD" not in {e["Name"] for e in api["Environment"]}
    # CloudFront straight to the task: only the last X-Forwarded-For entry is the viewer.
    assert {e["Name"]: e["Value"] for e in api["Environment"]}["TSP_TRUSTED_PROXY_HOPS"] == "1"


def _api_secret_refs(t) -> dict[str, str]:
    """Each API secret variable and the logical id of the Secrets Manager secret it reads."""
    out = {}
    for r in t.find_resources("AWS::ECS::TaskDefinition").values():
        c = r["Properties"]["ContainerDefinitions"][0]
        if any(s["Name"] == "DB_MIGRATE_USER" for s in c.get("Secrets", [])):
            for s in c["Secrets"]:
                out[s["Name"]] = json.dumps(s["ValueFrom"])
    return out


def _secret_id(t, username: str) -> str:
    return next(
        k
        for k, r in t.find_resources("AWS::SecretsManager::Secret").items()
        if json.loads(
            r["Properties"].get("GenerateSecretString", {}).get("SecretStringTemplate", "{}")
        ).get("username")
        == username
    )


@pytest.mark.parametrize("mode", ["host", "rds"])
def test_the_api_connects_as_its_own_role_and_migrates_as_the_owner(mode):
    t = backend(database=DatabaseConfig(mode=mode))
    refs = _api_secret_refs(t)
    app_secret = _secret_id(t, "tsp_app")
    assert app_secret in refs["DB_USER"] and app_secret in refs["DB_PASSWORD"]
    for owner_var in ("DB_MIGRATE_USER", "DB_MIGRATE_PASSWORD"):
        assert app_secret not in refs[owner_var]
    if mode == "host":
        owner_secret = _secret_id(t, "app")
        assert (
            owner_secret in refs["DB_MIGRATE_USER"] and owner_secret in refs["DB_MIGRATE_PASSWORD"]
        )
        # the Postgres container itself is still created by the owner
        pg = next(
            c
            for r in t.find_resources("AWS::ECS::TaskDefinition").values()
            for c in r["Properties"]["ContainerDefinitions"]
            if any(s["Name"] == "POSTGRES_USER" for s in c.get("Secrets", []))
        )
        assert owner_secret in json.dumps(pg["Secrets"])


def test_the_app_role_must_differ_from_the_owner():
    with pytest.raises(ValueError, match="must differ"):
        DatabaseConfig(username="app", app_username="app")
    with pytest.raises(ValueError):
        DatabaseConfig(app_username="App-Role")


def test_instance_role_cannot_reach_other_buckets():
    blob = json.dumps(backend().find_resources("AWS::IAM::Policy"))
    assert "s3:*" not in blob


def test_dynamodb_is_on_demand_with_pitr_and_protection():
    t = backend()
    t.has_resource(
        "AWS::DynamoDB::Table",
        {
            "DeletionPolicy": "Retain",
            "Properties": {
                "BillingMode": "PAY_PER_REQUEST",
                "DeletionProtectionEnabled": True,
                "PointInTimeRecoverySpecification": {"PointInTimeRecoveryEnabled": True},
                "TimeToLiveSpecification": {"AttributeName": "expires_at", "Enabled": True},
            },
        },
    )


def test_user_pool_is_essentials_with_passkeys_and_pkce_clients():
    t = backend()
    pool = next(iter(t.find_resources("AWS::Cognito::UserPool").values()))["Properties"]
    assert pool["UserPoolTier"] == "ESSENTIALS" and pool["DeletionProtection"] == "ACTIVE"
    assert set(pool["Policies"]["SignInPolicy"]["AllowedFirstAuthFactors"]) == {
        "PASSWORD",
        "WEB_AUTHN",
    }
    assert pool["Policies"]["PasswordPolicy"]["RequireSymbols"] is True
    clients = {
        k: v
        for k, v in t.find_resources("AWS::Cognito::UserPoolClient").items()
        if "staff" not in v["Properties"]["ClientName"]
    }
    assert len(clients) == 2
    for c in clients.values():
        p = c["Properties"]
        assert p["GenerateSecret"] is False and p["AllowedOAuthFlows"] == ["code"]


def test_email_codes_are_offered_only_with_an_ses_sender():
    t = backend(auth=AuthConfig(ses_from="no-reply@example.com"))
    pools = t.find_resources("AWS::Cognito::UserPool").values()
    users = next(
        p["Properties"] for p in pools if p["Properties"]["UserPoolName"].endswith("-users")
    )
    assert "EMAIL_OTP" in users["Policies"]["SignInPolicy"]["AllowedFirstAuthFactors"]
    assert users["EmailConfiguration"]["EmailSendingAccount"] == "DEVELOPER"


def test_the_host_root_volume_holds_the_ecs_image():
    t = backend()
    launch = next(iter(t.find_resources("AWS::EC2::LaunchTemplate").values()))["Properties"]
    [root] = launch["LaunchTemplateData"]["BlockDeviceMappings"]
    assert root["DeviceName"] == "/dev/xvda" and root["Ebs"]["VolumeSize"] == 30
    with pytest.raises(ValueError):
        ComputeConfig(root_volume_gb=16)


def test_alarms_cover_host_disk_backup_and_budget():
    t = backend()
    names = {
        a["Properties"]["AlarmDescription"]
        for a in t.find_resources("AWS::CloudWatch::Alarm").values()
    }
    assert any("status check" in n for n in names)
    assert any("/data above 80%" in n for n in names)
    assert any("backups stopped" in n.lower() for n in names)
    t.resource_count_is("AWS::Budgets::Budget", 1)
    backup = next(
        a["Properties"]
        for a in t.find_resources("AWS::CloudWatch::Alarm").values()
        if "backups" in a["Properties"]["AlarmDescription"].lower()
    )
    assert backup["TreatMissingData"] == "breaching"  # a dead sidecar must alarm


def test_cloudfront_5xx_alarm_lives_in_the_edge_stack():
    Template.from_stack(stage().edge).has_resource_properties(
        "AWS::CloudWatch::Alarm", {"MetricName": "5xxErrorRate"}
    )


def test_registry_has_api_and_postgres_repos():
    Template.from_stack(stage().registry).resource_count_is("AWS::ECR::Repository", 2)


# -- scaling modes (stage 1+) ----------------------------------------------------------------


def test_rds_mode_drops_the_container_and_uses_managed_secret_fields():
    t = backend(database=DatabaseConfig(mode="rds"))
    assert "tsp-prod-postgres" not in services(t)
    t.has_resource(
        "AWS::RDS::DBInstance",
        {
            "DeletionPolicy": "Snapshot",
            "Properties": Match.object_like(
                {"DeletionProtection": True, "PubliclyAccessible": False, "StorageEncrypted": True}
            ),
        },
    )
    api_secrets = {
        s["Name"]
        for r in t.find_resources("AWS::ECS::TaskDefinition").values()
        for c in r["Properties"]["ContainerDefinitions"]
        for s in c.get("Secrets", [])
    }
    assert {"DB_HOST", "DB_USER", "DB_PASSWORD"} <= api_secrets


def test_rds_migration_window_keeps_both():
    t = backend(database=DatabaseConfig(mode="rds", keep_host_container=True))
    assert "tsp-prod-postgres" in services(t)
    t.resource_count_is("AWS::RDS::DBInstance", 1)


def test_rds_is_only_reachable_from_the_host():
    t = backend(database=DatabaseConfig(mode="rds"))
    t.has_resource_properties(
        "AWS::EC2::SecurityGroupIngress",
        Match.object_like(
            {"FromPort": 5432, "ToPort": 5432, "SourceSecurityGroupId": Match.any_value()}
        ),
    )


def test_aurora_mode_is_serverless_v2():
    t = backend(database=DatabaseConfig(mode="aurora"))
    t.has_resource_properties(
        "AWS::RDS::DBCluster",
        {
            "ServerlessV2ScalingConfiguration": {"MinCapacity": 0.5, "MaxCapacity": 4},
            "DeletionProtection": True,
        },
    )


def test_elasticache_mode_uses_tls_url_and_drops_valkey_container():
    t = backend(cache=CacheConfig(mode="elasticache"))
    assert "tsp-prod-valkey" not in services(t)
    t.resource_count_is("AWS::ElastiCache::ServerlessCache", 1)
    assert "rediss://" in json.dumps(t.to_json())


def test_cache_none_has_no_cache_anywhere():
    t = backend(cache=CacheConfig(mode="none"))
    assert "tsp-prod-valkey" not in services(t)
    t.resource_count_is("AWS::ElastiCache::ServerlessCache", 0)
    assert "CACHE_URL" not in json.dumps(t.to_json())


def test_social_providers_and_custom_domain_modes_synthesize():
    s = stage(
        auth=AuthConfig(
            google=True, apple=True, custom_domain=True, ses_from="no-reply@example.com"
        )
    )
    t = Template.from_stack(s.backend)
    t.resource_count_is("AWS::Cognito::UserPoolIdentityProvider", 2)
    t.has_resource_properties("AWS::Cognito::UserPoolDomain", {"Domain": "auth.example.com"})
    t.has_resource_properties(
        "AWS::Cognito::UserPool",
        {"EmailConfiguration": Match.object_like({"EmailSendingAccount": "DEVELOPER"})},
    )
    Template.from_stack(s.auth_cert).has_resource_properties(
        "AWS::CertificateManager::Certificate", {"DomainName": "auth.example.com"}
    )
    blob = json.dumps(t.to_json())
    assert "resolve:secretsmanager:/tsp-prod/auth/google" in blob
    idps = t.find_resources("AWS::Cognito::UserPoolIdentityProvider").values()
    mappings = [i["Properties"]["AttributeMapping"] for i in idps]
    assert len(mappings) == 2
    assert all(m["email_verified"] == "email_verified" for m in mappings)


@pytest.mark.parametrize(
    "overrides",
    [
        {"database": DatabaseConfig(mode="rds"), "cache": CacheConfig(mode="elasticache")},
        {"database": DatabaseConfig(mode="aurora")},
        {"auth": AuthConfig(google=True, apple=True, custom_domain=True)},
    ],
    ids=["stage1-managed", "aurora", "social-custom-domain"],
)
def test_every_mode_passes_security_checks(overrides):
    app = new_app()
    AppStage(app, "t", config=make_config(**overrides))
    enable_checks(app)
    app.synth()


# -- compliance support ------------------------------------------------------------------------


def test_exports_bucket_is_private_short_lived_and_retained():
    t = backend()
    buckets = [
        r
        for r in t.find_resources("AWS::S3::Bucket").values()
        if any(
            rule.get("ExpirationInDays") == 7
            for rule in r["Properties"].get("LifecycleConfiguration", {}).get("Rules", [])
        )
    ]
    assert len(buckets) == 1 and buckets[0]["DeletionPolicy"] == "Retain"
    assert buckets[0]["Properties"]["PublicAccessBlockConfiguration"]["BlockPublicAcls"] is True


def test_api_role_can_manage_only_this_pools_users_and_only_export_objects():
    blob = json.dumps(backend().find_resources("AWS::IAM::Policy"))
    for action in (
        "AdminDeleteUser",
        "AdminDisableUser",
        "AdminEnableUser",
        "AdminUserGlobalSignOut",
        "ListUsers",
    ):
        assert f"cognito-idp:{action}" in blob
    assert "cognito-idp:*" not in blob and "exports/*" in blob


def test_single_sign_on_permissions_only_when_switched_on():
    off = json.dumps(backend().to_json())
    assert "CreateIdentityProvider" not in off and "TSP_SSO_FEDERATION" not in off
    on = backend(auth=AuthConfig(sso=True))
    blob = json.dumps(on.find_resources("AWS::IAM::Policy"))
    for action in (
        "CreateIdentityProvider",
        "DescribeIdentityProvider",
        "UpdateIdentityProvider",
        "DeleteIdentityProvider",
        "DescribeUserPoolClient",
        "UpdateUserPoolClient",
    ):
        assert f"cognito-idp:{action}" in blob
    assert "cognito-idp:*" not in blob and "TSP_SSO_FEDERATION" in json.dumps(on.to_json())


def test_api_receives_compliance_settings():
    blob = json.dumps(backend().to_json())
    assert "EXPORT_BUCKET" in blob and "COGNITO_USER_POOL_ID" in blob


def test_log_retention_is_configurable_and_validated():
    from tsp.infra import EnvConfig

    t = Template.from_stack(stage(log_retention_days=180).backend)
    assert {
        g["Properties"].get("RetentionInDays")
        for g in t.find_resources("AWS::Logs::LogGroup").values()
    } == {180}
    with pytest.raises(ValueError, match="log_retention_days"):
        EnvConfig(**{**make_config().model_dump(), "log_retention_days": 15})


# -- staff console -----------------------------------------------------------------------------


def staff_pool(t: Template) -> dict:
    pools = [
        p["Properties"]
        for p in t.find_resources("AWS::Cognito::UserPool").values()
        if p["Properties"]["UserPoolName"].endswith("-staff")
    ]
    assert len(pools) == 1
    return pools[0]


def test_staff_pool_is_closed_mfa_required_and_separate_from_customers():
    t = backend()
    pool = staff_pool(t)
    assert pool["MfaConfiguration"] == "ON" and pool["EnabledMfas"] == ["SOFTWARE_TOKEN_MFA"]
    assert pool["AdminCreateUserConfig"]["AllowAdminCreateUserOnly"] is True
    assert (
        pool["DeletionProtection"] == "ACTIVE"
        and pool["Policies"]["PasswordPolicy"]["MinimumLength"] >= 14
    )
    customers = [
        p["Properties"]
        for p in t.find_resources("AWS::Cognito::UserPool").values()
        if p["Properties"]["UserPoolName"].endswith("-users")
    ]
    assert (
        len(customers) == 1
        and customers[0]["AdminCreateUserConfig"]["AllowAdminCreateUserOnly"] is False
    )


def test_staff_groups_and_confidential_client():
    t = backend()
    groups = {
        g["Properties"]["GroupName"]
        for g in t.find_resources("AWS::Cognito::UserPoolGroup").values()
    }
    assert groups == {"support", "finance", "superadmin"}
    client = next(
        c["Properties"]
        for c in t.find_resources("AWS::Cognito::UserPoolClient").values()
        if c["Properties"]["ClientName"].endswith("staff-console")
    )
    assert client["GenerateSecret"] is True and client["AllowedOAuthFlows"] == ["code"]
    assert client["CallbackURLs"] == ["https://app.example.com/api/admin/oidc/callback"]
    assert client["RefreshTokenValidity"] == 480  # minutes: an 8 hour working day


def test_console_secret_is_injected_not_written_into_the_task():
    t = backend()
    blob = json.dumps(t.to_json())
    api = next(
        c
        for r in t.find_resources("AWS::ECS::TaskDefinition").values()
        for c in r["Properties"]["ContainerDefinitions"]
        if any(e["Name"] == "ADMIN_ISSUER" for e in c.get("Environment", []))
    )
    assert "ADMIN_CLIENT_SECRET" in {s["Name"] for s in api["Secrets"]}
    assert "ADMIN_CLIENT_SECRET" not in {e["Name"] for e in api["Environment"]}
    assert "ADMIN_EXTERNAL_URL" in blob


def test_console_can_be_switched_off():
    from tsp.infra import AdminConfig

    t = backend(admin=AdminConfig(enabled=False))
    assert "ADMIN_ISSUER" not in json.dumps(t.to_json())
    assert not [
        p
        for p in t.find_resources("AWS::Cognito::UserPool").values()
        if p["Properties"]["UserPoolName"].endswith("-staff")
    ]


def test_console_allowed_networks_reach_the_api():
    from tsp.infra import AdminConfig

    t = backend(admin=AdminConfig(allowed_cidrs=["203.0.113.0/24", "198.51.100.7/32"]))
    assert "203.0.113.0/24,198.51.100.7/32" in json.dumps(t.to_json())


# -- payments ----------------------------------------------------------------------------------


def _payments_cfg(**kw):
    from tsp.infra import PaymentsConfig, SellerConfig

    seller = SellerConfig(
        legal_name="Acme Pvt Ltd",
        gstin="29AAAPL1234C1ZF",
        address="Bengaluru",
        state_code="29",
        sac="998314",
    )
    return PaymentsConfig(razorpay=True, seller=seller, **kw)


def test_payments_off_by_default_means_no_billing_resources():
    blob = json.dumps(backend().to_json())
    assert "INVOICE_BUCKET" not in blob and "RAZORPAY" not in blob


def test_razorpay_secrets_are_injected_from_secrets_manager_not_the_template():
    t = backend(payments=_payments_cfg())
    api = next(
        c
        for r in t.find_resources("AWS::ECS::TaskDefinition").values()
        for c in r["Properties"]["ContainerDefinitions"]
        if any(e["Name"] == "INVOICE_BUCKET" for e in c.get("Environment", []))
    )
    assert {"RAZORPAY_KEY_ID", "RAZORPAY_KEY_SECRET", "RAZORPAY_WEBHOOK_SECRET"} <= {
        s["Name"] for s in api["Secrets"]
    }
    env = {e["Name"]: e["Value"] for e in api["Environment"]}
    assert env["SELLER_GSTIN"] == "29AAAPL1234C1ZF" and not any(
        "SECRET" in k for k in env if k.startswith("RAZORPAY")
    )
    assert "STRIPE_SECRET_KEY" not in {s["Name"] for s in api["Secrets"]}


def test_invoices_bucket_is_private_versioned_and_retained():
    t = backend(payments=_payments_cfg())
    invoices = [
        r
        for r in t.find_resources("AWS::S3::Bucket").values()
        if r["Properties"]
        .get("LifecycleConfiguration", {})
        .get("Rules", [{}])[0]
        .get("NoncurrentVersionExpiration", {})
        .get("NoncurrentDays")
        == 90
    ]
    assert len(invoices) == 1 and invoices[0]["DeletionPolicy"] == "Retain"
    assert invoices[0]["Properties"]["VersioningConfiguration"]["Status"] == "Enabled"


def test_stripe_adds_its_secrets_and_return_urls():
    from tsp.infra import PaymentsConfig

    blob = json.dumps(backend(payments=PaymentsConfig(stripe=True)).to_json())
    assert "STRIPE_SECRET_KEY" in blob and "https://app.example.com/app/billing/success" in blob


def test_e_invoicing_takes_its_sign_in_from_secrets_manager():
    from tsp.infra import EInvoiceConfig, PaymentsConfig, SellerConfig

    seller = SellerConfig(
        legal_name="Acme Pvt Ltd",
        gstin="29AAAPL1234C1ZF",
        address="1 MG Road",
        state_code="29",
        sac="998314",
        city="Bengaluru",
        pincode="560001",
    )
    einvoice = EInvoiceConfig(base_url="https://gsp.example", from_date="2027-01-01")
    t = backend(payments=PaymentsConfig(razorpay=True, seller=seller, einvoice=einvoice))
    api = next(
        c
        for r in t.find_resources("AWS::ECS::TaskDefinition").values()
        for c in r["Properties"]["ContainerDefinitions"]
        if any(e["Name"] == "INVOICE_BUCKET" for e in c.get("Environment", []))
    )
    env = {e["Name"]: e["Value"] for e in api["Environment"]}
    assert (env["EINVOICE_BASE_URL"], env["EINVOICE_FROM"]) == ("https://gsp.example", "2027-01-01")
    assert (env["SELLER_CITY"], env["SELLER_PINCODE"]) == ("Bengaluru", "560001")
    assert "EINVOICE_HEADERS" in {s["Name"] for s in api["Secrets"]}
    assert "EINVOICE_HEADERS" not in env
    with pytest.raises(ValueError, match="city and PIN"):
        PaymentsConfig(razorpay=True, einvoice=einvoice)


def test_payments_mode_passes_security_checks():
    app = new_app()
    AppStage(app, "t", config=make_config(payments=_payments_cfg(stripe=True)))
    enable_checks(app)
    app.synth()


# -- email -------------------------------------------------------------------------------------


def _mail_cfg(**kw):
    from tsp.infra import NotifyConfig

    return NotifyConfig(
        enabled=True, domain="example.com", from_address="no-reply@example.com", brand="Acme", **kw
    )


def test_mail_is_off_by_default():
    blob = json.dumps(backend().to_json())
    assert "SES_FROM" not in blob and "AWS::SES::EmailIdentity" not in blob


def test_mail_needs_a_matching_domain_and_sender():
    from tsp.infra import NotifyConfig

    with pytest.raises(ValueError, match="domain"):
        NotifyConfig(enabled=True, domain="example.com", from_address="no-reply@other.com")


def test_ses_has_dkim_two_config_sets_and_bounce_and_complaint_events():
    t = backend(notify=_mail_cfg())
    t.has_resource_properties(
        "AWS::SES::EmailIdentity",
        Match.object_like(
            {
                "EmailIdentity": "example.com",
                "MailFromAttributes": Match.object_like({"MailFromDomain": "mail.example.com"}),
            }
        ),
    )
    sets = {
        c["Properties"]["Name"] for c in t.find_resources("AWS::SES::ConfigurationSet").values()
    }
    assert sets == {"tsp-prod-transactional", "tsp-prod-marketing"}
    events = t.find_resources("AWS::SES::ConfigurationSetEventDestination")
    assert len(events) == 2
    for e in events.values():
        assert set(e["Properties"]["EventDestination"]["MatchingEventTypes"]) == {
            "bounce",
            "complaint",
        }
    outputs = t.to_json()["Outputs"]
    assert (
        sum("Dkim" in k for k in outputs) == 6
    )  # three CNAME names and values to add at the registrar


def test_events_arrive_through_an_encrypted_queue_with_a_dead_letter_queue():
    t = backend(notify=_mail_cfg())
    queues = t.find_resources("AWS::SQS::Queue")
    main = next(q for q in queues.values() if "RedrivePolicy" in q["Properties"])
    assert (
        main["Properties"]["RedrivePolicy"]["maxReceiveCount"] == 5
        and main["Properties"]["SqsManagedSseEnabled"] is True
    )
    assert len(queues) == 2


def test_api_may_send_only_from_this_identity_and_read_only_this_queue():
    t = backend(notify=_mail_cfg())
    blob = json.dumps(t.find_resources("AWS::IAM::Policy"))
    assert (
        "ses:SendEmail" in blob
        and "ses:*" not in blob
        and "sqs:ReceiveMessage" in blob
        and "sqs:*" not in blob
    )


def test_mail_settings_and_signing_secret_reach_the_api():
    t = backend(notify=_mail_cfg(footer="Acme Pvt Ltd"))
    api = next(
        c
        for r in t.find_resources("AWS::ECS::TaskDefinition").values()
        for c in r["Properties"]["ContainerDefinitions"]
        if any(e["Name"] == "SES_FROM" for e in c.get("Environment", []))
    )
    env = {e["Name"]: e.get("Value") for e in api["Environment"]}
    assert (
        env["BRAND_NAME"] == "Acme"
        and env["APP_URL"] == "https://app.example.com"
        and env["EMAIL_FOOTER"] == "Acme Pvt Ltd"
    )
    assert "NOTIFY_SECRET" in {s["Name"] for s in api["Secrets"]}
    assert "NOTIFY_SECRET" not in env


def test_mail_mode_passes_security_checks():
    app = new_app()
    AppStage(app, "t", config=make_config(notify=_mail_cfg()))
    enable_checks(app)
    app.synth()


# -- growth and the site's browser policy ------------------------------------------------------


def test_captcha_secret_is_injected_only_when_enabled():
    from tsp.infra import GrowthConfig

    off = backend()
    assert "CAPTCHA_SECRET" not in json.dumps(off.to_json())
    t = backend(growth=GrowthConfig(captcha="turnstile"))
    api = next(
        c
        for r in t.find_resources("AWS::ECS::TaskDefinition").values()
        for c in r["Properties"]["ContainerDefinitions"]
        if any(
            e["Name"] == "CAPTCHA_PROVIDER" and e.get("Value") == "turnstile"
            for e in c.get("Environment", [])
        )
    )
    assert "CAPTCHA_SECRET" in {s["Name"] for s in api["Secrets"]}


def test_site_has_a_strict_security_header_policy_but_the_api_path_does_not():
    edge = Template.from_stack(stage().edge)
    pol = next(iter(edge.find_resources("AWS::CloudFront::ResponseHeadersPolicy").values()))[
        "Properties"
    ]["ResponseHeadersPolicyConfig"]
    csp = pol["SecurityHeadersConfig"]["ContentSecurityPolicy"]["ContentSecurityPolicy"]
    assert (
        "frame-ancestors 'none'" in csp
        and "object-src 'none'" in csp
        and "script-src 'self'" in csp
        and "'unsafe-inline'" not in csp.split("style-src")[0]
    )
    assert (
        pol["SecurityHeadersConfig"]["StrictTransportSecurity"]["AccessControlMaxAgeSec"]
        == 31536000
    )
    assert pol["SecurityHeadersConfig"]["FrameOptions"]["FrameOption"] == "DENY"
    assert any(h["Header"] == "Permissions-Policy" for h in pol["CustomHeadersConfig"]["Items"])
    dist = next(iter(edge.find_resources("AWS::CloudFront::Distribution").values()))["Properties"][
        "DistributionConfig"
    ]
    assert "ResponseHeadersPolicyId" in dist["DefaultCacheBehavior"]
    assert (
        "ResponseHeadersPolicyId" not in dist["CacheBehaviors"][0]
    )  # /api/*: the console's pages need inline scripts


def test_csp_can_be_overridden():
    from tsp.infra import EdgeConfig

    edge = Template.from_stack(stage(edge=EdgeConfig(csp="default-src 'none'")).edge)
    assert "default-src 'none'" in json.dumps(edge.to_json())


def test_edge_function_serves_directory_pages_and_the_app_fallback():
    edge = Template.from_stack(stage().edge)
    fn = next(iter(edge.find_resources("AWS::CloudFront::Function").values()))["Properties"][
        "FunctionCode"
    ]
    assert "'/index.html'" in fn and "/app/index.html" in fn and "/api/" in fn
    assert "uri.indexOf('.') !== -1" in fn  # files with an extension are served as they are


# -- uploads and the AI gateway ----------------------------------------------------------------


def test_uploads_are_opt_in_private_and_cors_limited_to_the_site():
    from tsp.infra import UploadsConfig

    assert "UPLOAD_BUCKET" not in json.dumps(backend().to_json())
    t = backend(uploads=UploadsConfig(enabled=True, max_mb=25, org_quota_mb=2048))
    buckets = [
        r
        for r in t.find_resources("AWS::S3::Bucket").values()
        if "CorsConfiguration" in r["Properties"]
    ]
    assert len(buckets) == 1 and buckets[0]["DeletionPolicy"] == "Retain"
    rule = buckets[0]["Properties"]["CorsConfiguration"]["CorsRules"][0]
    assert rule["AllowedOrigins"] == ["https://app.example.com"] and set(
        rule["AllowedMethods"]
    ) == {"POST", "GET"}
    assert buckets[0]["Properties"]["PublicAccessBlockConfiguration"]["BlockPublicAcls"] is True
    api = next(
        c
        for r in t.find_resources("AWS::ECS::TaskDefinition").values()
        for c in r["Properties"]["ContainerDefinitions"]
        if any(e["Name"] == "UPLOAD_MAX_MB" for e in c.get("Environment", []))
    )
    assert {e["Name"]: e.get("Value") for e in api["Environment"]}["UPLOAD_ORG_QUOTA_MB"] == "2048"
    blob = json.dumps(t.find_resources("AWS::IAM::Policy"))
    assert "s3:DeleteObject" in blob and "uploads/*" in blob


def test_ai_provider_keys_are_injected_from_secrets_manager_by_name():
    from tsp.infra import AiConfig

    t = backend(ai=AiConfig(provider_keys=["GROQ_KEY", "OPENROUTER_KEY"], credits_per_1k_out=5))
    api = next(
        c
        for r in t.find_resources("AWS::ECS::TaskDefinition").values()
        for c in r["Properties"]["ContainerDefinitions"]
        if any(e["Name"] == "AI_CREDITS_PER_1K_OUT" for e in c.get("Environment", []))
    )
    env = {e["Name"]: e.get("Value") for e in api["Environment"]}
    assert (
        env["AI_DEFAULT_RPM"] == "20"
        and env["AI_CREDITS_PER_1K_OUT"] == "5.0"
        and env["AI_VERIFY_FREE_ONLY"] == "1"
    )
    assert {"GROQ_KEY", "OPENROUTER_KEY"} <= {s["Name"] for s in api["Secrets"]}
    assert "GROQ_KEY" not in env


def test_stack_exposes_what_the_web_app_needs_to_sign_in():
    out = backend().to_json()["Outputs"]
    assert {"UserPoolWebClientId", "HostedLoginUrl", "UserPoolIssuer"} <= set(out)


def test_uploads_and_ai_modes_pass_security_checks():
    from tsp.infra import AiConfig, UploadsConfig

    app = new_app()
    AppStage(
        app,
        "t",
        config=make_config(
            uploads=UploadsConfig(enabled=True), ai=AiConfig(provider_keys=["GROQ_KEY"])
        ),
    )
    enable_checks(app)
    app.synth()


# -- vector search ---------------------------------------------------------------------------


def test_pgvector_default_adds_settings_but_no_resources():
    t = backend()
    assert not t.find_resources("AWS::S3Vectors::VectorBucket")
    api = next(
        c
        for r in t.find_resources("AWS::ECS::TaskDefinition").values()
        for c in r["Properties"]["ContainerDefinitions"]
        if any(e["Name"] == "VECTOR_DIMS" for e in c.get("Environment", []))
    )
    env = {e["Name"]: e.get("Value") for e in api["Environment"]}
    assert (
        env["VECTOR_BACKEND"] == "pgvector"
        and env["VECTOR_DIMS"] == "1024"
        and "VECTOR_S3_BUCKET" not in env
    )


def test_s3vectors_mode_creates_a_retained_bucket_and_scopes_access_to_it():
    from tsp.infra import VectorConfig

    t = backend(vector=VectorConfig(mode="s3vectors", dims=768, max_chunks_per_org=500_000))
    (bucket,) = t.find_resources("AWS::S3Vectors::VectorBucket").values()
    assert bucket["DeletionPolicy"] == "Retain"
    blob = json.dumps(t.find_resources("AWS::IAM::Policy"))
    assert "s3vectors:QueryVectors" in blob and "/index/*" in blob
    api = next(
        c
        for r in t.find_resources("AWS::ECS::TaskDefinition").values()
        for c in r["Properties"]["ContainerDefinitions"]
        if any(e["Name"] == "VECTOR_S3_BUCKET" for e in c.get("Environment", []))
    )
    env = {e["Name"]: e.get("Value") for e in api["Environment"]}
    assert env["VECTOR_DIMS"] == "768" and env["VECTOR_MAX_CHUNKS_PER_ORG"] == "500000"


def test_opensearch_backend_is_refused_until_it_exists():
    from tsp.infra import VectorConfig

    with pytest.raises(ValueError, match="not implemented"):
        VectorConfig(mode="opensearch")


def test_s3vectors_mode_passes_security_checks():
    from tsp.infra import VectorConfig

    app = new_app()
    AppStage(app, "t", config=make_config(vector=VectorConfig(mode="s3vectors")))
    enable_checks(app)
    app.synth()


# -- website ingestion -------------------------------------------------------------------------


def test_crawl_off_by_default_adds_nothing():
    t = backend()
    assert not json.dumps(t.to_json()).count("CRAWL_")
    assert not [
        r
        for r in t.find_resources("AWS::ECS::TaskDefinition").values()
        if r["Properties"].get("RequiresCompatibilities") == ["FARGATE"]
    ]


def test_render_needs_crawl_enabled():
    from tsp.infra import CrawlConfig

    with pytest.raises(ValueError, match="crawl.enabled"):
        CrawlConfig(render="fargate")


def test_fargate_render_task_is_locked_down_and_the_api_gets_the_token():
    from tsp.infra import CrawlConfig

    t = backend(crawl=CrawlConfig(enabled=True, render="fargate", idle_exit_minutes=5))
    (task,) = [
        r["Properties"]
        for r in t.find_resources("AWS::ECS::TaskDefinition").values()
        if r["Properties"].get("RequiresCompatibilities") == ["FARGATE"]
    ]
    assert task["RuntimePlatform"]["CpuArchitecture"] == "ARM64"
    (c,) = task["ContainerDefinitions"]
    env = {e["Name"]: e["Value"] for e in c["Environment"]}
    assert (
        env["CRAWL_API_URL"] == "https://app.example.com/api"
        and env["CRAWL_IDLE_EXIT_MINUTES"] == "5"
    )
    assert [s["Name"] for s in c["Secrets"]] == ["CRAWL_RENDER_TOKEN"]
    # nothing in the task role: the worker needs no AWS permissions at all
    role_ref = task["TaskRoleArn"]["Fn::GetAtt"][0]
    policies = [
        p
        for p in t.find_resources("AWS::IAM::Policy").values()
        if any(r.get("Ref") == role_ref for r in p["Properties"]["Roles"])
    ]
    assert policies == []
    # no inbound at all on its security group
    (sg,) = [
        r["Properties"]
        for r in t.find_resources("AWS::EC2::SecurityGroup").values()
        if "Render worker" in r["Properties"].get("GroupDescription", "")
    ]
    assert not sg.get("SecurityGroupIngress")
    assert all(e.get("CidrIp") == "0.0.0.0/0" for e in sg["SecurityGroupEgress"])
    # the API container gets the switch and the token
    api = next(
        c
        for r in t.find_resources("AWS::ECS::TaskDefinition").values()
        for c in r["Properties"]["ContainerDefinitions"]
        if any(e["Name"] == "CRAWL_RENDER" for e in c.get("Environment", []))
        and c["Name"] != "render"
    )
    assert "CRAWL_RENDER_TOKEN" in [s["Name"] for s in api["Secrets"]]
    outputs = json.dumps(t.to_json()["Outputs"])
    assert "aws ecs run-task" in outputs and "FARGATE_SPOT" in outputs


def test_fargate_render_passes_security_checks():
    from tsp.infra import CrawlConfig

    app = new_app()
    AppStage(app, "t", config=make_config(crawl=CrawlConfig(enabled=True, render="fargate")))
    enable_checks(app)
    app.synth()


def test_api_can_start_render_tasks_and_only_those():
    from tsp.infra import CrawlConfig

    t = backend(crawl=CrawlConfig(enabled=True, render="fargate", max_render_tasks=3))
    api = next(
        c
        for r in t.find_resources("AWS::ECS::TaskDefinition").values()
        for c in r["Properties"]["ContainerDefinitions"]
        if any(e["Name"] == "CRAWL_RENDER" for e in c.get("Environment", []))
        and c["Name"] != "render"
    )
    env = {e["Name"]: e["Value"] for e in api["Environment"]}
    assert env["CRAWL_RENDER_MAX_TASKS"] == "3"
    for k in (
        "CRAWL_RENDER_CLUSTER",
        "CRAWL_RENDER_TASK_DEFINITION",
        "CRAWL_RENDER_SUBNETS",
        "CRAWL_RENDER_SECURITY_GROUPS",
    ):
        assert k in env
    statements = [
        st
        for p in t.find_resources("AWS::IAM::Policy").values()
        for st in p["Properties"]["PolicyDocument"]["Statement"]
        if any(
            a.startswith(("ecs:RunTask", "ecs:ListTasks")) or a == "iam:PassRole"
            for a in _actions(st)
        )
    ]
    by_action = {a: st for st in statements for a in _actions(st)}
    run = by_action["ecs:RunTask"]
    assert "ArnEquals" in run["Condition"] and "ecs:cluster" in run["Condition"]["ArnEquals"]
    assert "task-definition" in json.dumps(run["Resource"]) and run["Resource"] != "*"
    lst = by_action["ecs:ListTasks"]
    assert lst["Resource"] == "*" and "ecs:cluster" in lst["Condition"]["ArnEquals"]
    pr = by_action["iam:PassRole"]
    assert pr["Condition"] == {"StringEquals": {"iam:PassedToService": "ecs-tasks.amazonaws.com"}}
    assert len(pr["Resource"]) == 2  # the task role and the execution role, nothing broader


def test_max_render_tasks_is_bounded():
    from tsp.infra import CrawlConfig

    for bad in (0, 11):
        with pytest.raises(ValueError):
            CrawlConfig(enabled=True, render="fargate", max_render_tasks=bad)


def _actions(statement):
    a = statement["Action"]
    return [a] if isinstance(a, str) else a


def test_render_alarms_exist_only_with_the_render_worker():
    from tsp.infra import CrawlConfig

    def alarms(**kw):
        t = backend(**kw)
        return {
            r["Properties"]["MetricName"]: r["Properties"]
            for r in t.find_resources("AWS::CloudWatch::Alarm").values()
            if r["Properties"].get("Namespace") == "TSP/Crawl"
        }

    assert alarms() == {} and alarms(crawl=CrawlConfig(enabled=True)) == {}
    got = alarms(crawl=CrawlConfig(enabled=True, render="fargate", render_queue_alarm_minutes=20))
    assert set(got) == {"RenderQueueAgeSeconds", "RenderJobsDead", "RenderStartFailures"}
    assert got["RenderQueueAgeSeconds"]["Threshold"] == 20 * 60
    assert got["RenderJobsDead"]["Threshold"] == 0


def test_api_may_publish_only_the_crawl_metric_namespace():
    from tsp.infra import CrawlConfig

    t = backend(crawl=CrawlConfig(enabled=True, render="fargate"))
    mine = [
        st
        for p in t.find_resources("AWS::IAM::Policy").values()
        for st in p["Properties"]["PolicyDocument"]["Statement"]
        if "cloudwatch:PutMetricData" in _actions(st)
        and st.get("Condition", {}).get("StringEquals", {}).get("cloudwatch:namespace")
        == "TSP/Crawl"
    ]
    assert len(mine) == 1 and mine[0]["Resource"] == "*"
    assert backend()  # without crawl nobody gets this grant
    t0 = backend()
    assert "TSP/Crawl" not in json.dumps(t0.to_json())


def test_vector_metrics_are_opt_in_with_their_alarms_and_a_namespace_scoped_grant():
    from tsp.infra import VectorConfig

    def api_env(t):
        c = next(
            c
            for r in t.find_resources("AWS::ECS::TaskDefinition").values()
            for c in r["Properties"]["ContainerDefinitions"]
            if any(e["Name"] == "VECTOR_DIMS" for e in c.get("Environment", []))
        )
        return {e["Name"]: e.get("Value") for e in c["Environment"]}

    off = backend()
    assert "VECTOR_METRICS" not in api_env(off) and "TSP/Vector" not in json.dumps(off.to_json())

    t = backend(
        vector=VectorConfig(metrics=True, search_p95_alarm_ms=1500, ingest_queue_alarm_minutes=10)
    )
    assert api_env(t)["VECTOR_METRICS"] == "cloudwatch"
    alarms = {
        r["Properties"]["MetricName"]: r["Properties"]
        for r in t.find_resources("AWS::CloudWatch::Alarm").values()
        if r["Properties"].get("Namespace") == "TSP/Vector"
    }
    assert set(alarms) == {"SearchLatency", "IngestQueueAgeSeconds", "IngestJobsDead"}
    assert alarms["SearchLatency"]["Threshold"] == 1500
    assert alarms["SearchLatency"]["ExtendedStatistic"] == "p95"
    assert alarms["IngestQueueAgeSeconds"]["Threshold"] == 10 * 60
    assert alarms["IngestJobsDead"]["Threshold"] == 0
    grants = [
        st
        for p in t.find_resources("AWS::IAM::Policy").values()
        for st in p["Properties"]["PolicyDocument"]["Statement"]
        if "cloudwatch:PutMetricData" in _actions(st)
        and st.get("Condition", {}).get("StringEquals", {}).get("cloudwatch:namespace")
        == "TSP/Vector"
    ]
    assert len(grants) == 1 and grants[0]["Resource"] == "*"


# -- the product's own settings --------------------------------------------------------------


def variables(c: dict) -> dict[str, str]:
    return {e["Name"]: e["Value"] for e in c["Environment"]}


def secret_names(c: dict) -> set[str]:
    return {s["Name"] for s in c["Secrets"]}


def test_app_env_and_app_secrets_reach_the_api_and_the_worker():
    s = worker_env(
        app_env={"CMS_PUBLIC_ORG": "org-1", "SITE_LANGUAGES": "en,hi"},
        app_secrets=["PAYWALL_SECRET"],
    )
    t = Template.from_stack(s.backend)
    for family in ("tsp-prod-api", "tsp-prod-worker"):
        c = container(t, family)
        env = variables(c)
        assert env["CMS_PUBLIC_ORG"] == "org-1" and env["SITE_LANGUAGES"] == "en,hi"
        assert "PAYWALL_SECRET" in secret_names(c) and "PAYWALL_SECRET" not in env
    assert "secret:/tsp-prod/app" in json.dumps(container(t, "tsp-prod-api")["Secrets"])


def test_no_app_secret_is_looked_up_unless_one_is_listed():
    assert "/tsp-prod/app" not in json.dumps(backend(app_env={"CMS_PUBLIC_ORG": "o"}).to_json())


@pytest.mark.parametrize(
    "overrides",
    [
        {"app_env": {"PAYWALL_SECRET": "x" * 32}},  # a secret in plain sight
        {"app_env": {"cms_public_org": "o"}},
        {"app_secrets": ["PAYWALL_SECRET", "PAYWALL_SECRET"]},
        {"app_env": {"SITE_LANGUAGES": "en"}, "app_secrets": ["SITE_LANGUAGES"]},
    ],
)
def test_app_settings_are_checked(overrides):
    with pytest.raises(ValueError, match="app_"):
        make_config(**overrides)


@pytest.mark.parametrize(
    "overrides",
    [
        {"app_env": {"TSP_ENV": "elsewhere"}},
        {"app_secrets": ["DB_PASSWORD"]},
    ],
)
def test_app_settings_cannot_replace_what_the_stack_sets(overrides):
    with pytest.raises(ValueError, match="cannot replace"):
        stage(**overrides)


def test_app_env_cannot_replace_the_workers_own_settings():
    with pytest.raises(ValueError, match="WORKER_ORG_ID"):
        worker_env(app_env={"WORKER_ORG_ID": "another"})
