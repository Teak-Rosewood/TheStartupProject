import pytest
from aws_cdk.assertions import Match, Template
from tsp.infra import AppStage, DomainConfig, EnvConfig, GithubConfig, new_app
from tsp.infra.config import AiConfig, UploadsConfig


def make_config(**overrides) -> EnvConfig:
    return EnvConfig(
        name="prod",
        account="123456789012",
        domain=DomainConfig(app="app.example.com", auth="auth.example.com"),
        github=GithubConfig(owner="acme", repo="startup"),
        alarm_email="ops@example.com",
        origin_verify_secret="x" * 32,
        **overrides,
    )


@pytest.fixture(scope="module")
def stage() -> AppStage:
    return AppStage(new_app(), "t", config=make_config())


@pytest.fixture(scope="module")
def backend(stage) -> Template:
    return Template.from_stack(stage.backend)


def test_no_nat_gateway(backend):
    backend.resource_count_is("AWS::EC2::NatGateway", 0)


def test_gateway_endpoints_for_s3_and_dynamodb(backend):
    backend.resource_count_is("AWS::EC2::VPCEndpoint", 2)


def test_host_ingress_only_from_prefix_list(backend):
    sgs = backend.find_resources("AWS::EC2::SecurityGroup")
    ingress = [i for sg in sgs.values() for i in sg["Properties"].get("SecurityGroupIngress", [])]
    assert not ingress, "ingress must be separate prefix-list rules, never inline CIDRs"
    rules = backend.find_resources("AWS::EC2::SecurityGroupIngress")
    assert len(rules) == 1
    props = next(iter(rules.values()))["Properties"]
    assert "SourcePrefixListId" in props and props["FromPort"] == 8000
    assert "CidrIp" not in props


def test_data_volume_is_retained_and_encrypted(backend):
    backend.has_resource(
        "AWS::EC2::Volume", {"DeletionPolicy": "Retain", "Properties": {"Encrypted": True}}
    )


def test_instance_requires_imdsv2_and_one_instance(backend):
    backend.has_resource_properties(
        "AWS::EC2::LaunchTemplate",
        {"LaunchTemplateData": {"MetadataOptions": {"HttpTokens": "required"}}},
    )
    backend.has_resource_properties(
        "AWS::AutoScaling::AutoScalingGroup", {"MinSize": "1", "MaxSize": "1"}
    )


def test_user_data_claims_ip_and_mounts_data(backend):
    lts = backend.find_resources("AWS::EC2::LaunchTemplate")
    blob = str(next(iter(lts.values())))
    for needle in ("associate-address", "attach-volume", "mkfs", "/data/postgres"):
        assert needle in blob


def test_api_service_stops_before_starting_and_rolls_back(backend):
    backend.has_resource_properties(
        "AWS::ECS::Service",
        {
            "DeploymentConfiguration": {
                "MinimumHealthyPercent": 0,
                "MaximumPercent": 100,
                "DeploymentCircuitBreaker": {"Enable": True, "Rollback": True},
            }
        },
    )


def test_task_uses_host_networking(backend):
    backend.has_resource_properties("AWS::ECS::TaskDefinition", {"NetworkMode": "host"})


def test_ecr_is_immutable_scanned_and_retained(stage):
    Template.from_stack(stage.registry).has_resource(
        "AWS::ECR::Repository",
        {
            "DeletionPolicy": "Retain",
            "Properties": {
                "ImageTagMutability": "IMMUTABLE",
                "ImageScanningConfiguration": {"ScanOnPush": True},
            },
        },
    )


def test_edge_serves_api_path_and_spa(stage):
    edge = Template.from_stack(stage.edge)
    edge.has_resource_properties(
        "AWS::CloudFront::Distribution",
        {
            "DistributionConfig": {
                "Aliases": ["app.example.com"],
                "CacheBehaviors": [
                    Match.object_like(
                        {"PathPattern": "/api/*", "ViewerProtocolPolicy": "https-only"}
                    )
                ],
            }
        },
    )
    edge.has_resource("AWS::S3::Bucket", {"DeletionPolicy": "Retain"})


def test_edge_sends_origin_verify_header(stage):
    edge = Template.from_stack(stage.edge)
    assert "X-Origin-Verify" in str(edge.to_json())


def test_edge_keeps_the_web_acl_it_is_given(stage):
    def web_acl(s):
        found = Template.from_stack(s.edge).find_resources("AWS::CloudFront::Distribution")
        return next(iter(found.values()))["Properties"]["DistributionConfig"].get("WebACLId")

    assert web_acl(stage) is None
    arn = "arn:aws:wafv2:us-east-1:123456789012:global/webacl/CreatedByCloudFront-1a2b/0f1e-2d3c"
    assert web_acl(AppStage(new_app(), "w", config=make_config(cloudfront_web_acl_arn=arn))) == arn
    with pytest.raises(ValueError):
        make_config(cloudfront_web_acl_arn=arn.replace("global", "regional"))


def test_stacks_are_termination_protected(stage):
    assert stage.backend.termination_protection and stage.edge.termination_protection


def test_deploy_role_is_scoped_to_environment(stage):
    oidc = Template.from_stack(stage.oidc)
    blob = str(oidc.to_json())
    assert "repo:acme/startup:environment:prod" in blob
    assert "repo:acme/startup:pull_request" in blob


def test_bad_secret_is_rejected():
    with pytest.raises(ValueError):
        EnvConfig(**{**make_config().model_dump(), "origin_verify_secret": "short"})


def test_drill_role_trusts_the_default_branch_from_config(stage):
    assert "repo:acme/startup:ref:refs/heads/master" in str(
        Template.from_stack(stage.oidc).to_json()
    )
    custom = AppStage(
        new_app(),
        "t2",
        config=EnvConfig(
            **{
                **make_config().model_dump(),
                "github": GithubConfig(owner="acme", repo="startup", branch="trunk"),
            }
        ),
    )
    assert "refs/heads/trunk" in str(Template.from_stack(custom.oidc).to_json())


def test_host_containers_must_fit_the_instance():
    from tsp.infra import CacheConfig, ComputeConfig, DatabaseConfig

    # Defaults on a t4g.small: API 512 + Postgres 768 + backup 128 + Valkey 320 = 1728 of 1792.
    assert make_config().host_memory_mib() == 1728
    with pytest.raises(ValueError, match="t4g.micro leaves 768 MiB"):
        make_config(compute=ComputeConfig(instance_type="t4g.micro"))
    small = make_config(
        compute=ComputeConfig(instance_type="t4g.micro", api_memory_mib=320),
        database=DatabaseConfig(memory_mib=256),
        cache=CacheConfig(memory_mib=64),
    )
    assert small.host_memory_mib() == 768
    # Managed database and no cache: only the API runs on the host.
    managed = make_config(
        compute=ComputeConfig(instance_type="t4g.nano", api_memory_mib=256),
        database=DatabaseConfig(mode="rds"),
        cache=CacheConfig(mode="none"),
    )
    assert managed.host_memory_mib() == 256
    # Unknown instance types are not checked.
    make_config(compute=ComputeConfig(instance_type="m7g.medium", api_memory_mib=4096))


def test_snapshot_retention_is_configurable():
    from tsp.infra import DatabaseConfig

    t = Template.from_stack(
        AppStage(
            new_app(), "s", config=make_config(database=DatabaseConfig(snapshot_retention=2))
        ).backend
    )
    t.has_resource_properties(
        "AWS::DLM::LifecyclePolicy",
        {
            "PolicyDetails": Match.object_like(
                {"Schedules": [Match.object_like({"RetainRule": {"Count": 2}})]}
            )
        },
    )


def _api_container(template: Template) -> dict:
    (td,) = [
        r
        for k, r in template.find_resources("AWS::ECS::TaskDefinition").items()
        if k.startswith("ApiTask")
    ]
    return td["Properties"]["ContainerDefinitions"][0]


def test_telemetry_is_off_by_default(backend):
    api = _api_container(backend)
    names = {e["Name"] for e in api["Environment"]} | {s["Name"] for s in api.get("Secrets", [])}
    assert not names & {"TSP_TRACING", "TSP_ERROR_TRACKER", "SENTRY_DSN"}
    assert not [n for n in names if n.startswith("OTEL_")]


def test_telemetry_turns_on_with_config_only():
    from tsp.infra import TelemetryConfig

    config = make_config(
        telemetry=TelemetryConfig(
            tracing=True,
            otlp_endpoint="https://otlp.example.com",
            otlp_headers_secret=True,
            error_tracker=True,
        )
    )
    api = _api_container(Template.from_stack(AppStage(new_app(), "o", config=config).backend))
    env = {e["Name"]: e["Value"] for e in api["Environment"]}
    assert env["TSP_TRACING"] == "otlp" and env["TSP_ERROR_TRACKER"] == "sentry"
    assert env["OTEL_EXPORTER_OTLP_ENDPOINT"] == "https://otlp.example.com"
    assert env["OTEL_SERVICE_NAME"] == f"{config.prefix}-api"
    assert env["TSP_TRACE_SAMPLE_RATIO"] == "0.1"
    secrets = {s["Name"] for s in api["Secrets"]}
    assert {"OTEL_EXPORTER_OTLP_HEADERS", "SENTRY_DSN"} <= secrets


def test_tracing_needs_an_https_endpoint():
    from tsp.infra import TelemetryConfig

    with pytest.raises(ValueError, match="otlp_endpoint"):
        TelemetryConfig(tracing=True)
    with pytest.raises(ValueError, match="otlp_endpoint"):
        TelemetryConfig(tracing=True, otlp_endpoint="http://collector:4318")


def _dashboard_body(template: Template) -> dict:
    import json

    (dash,) = template.find_resources("AWS::CloudWatch::Dashboard").values()
    body = dash["Properties"]["DashboardBody"]
    parts = body["Fn::Join"][1] if isinstance(body, dict) else [body]
    # Tokens (log group and alarm ARNs) become placeholders so the JSON parses.
    text = "".join(p if isinstance(p, str) else "TOKEN" for p in parts)
    return {"name": dash["Properties"]["DashboardName"], "body": json.loads(text)}


def test_one_overview_dashboard_with_alarms_host_and_api_log(stage, backend):
    backend.resource_count_is("AWS::CloudWatch::Dashboard", 1)
    dash = _dashboard_body(backend)
    assert dash["name"] == f"{make_config().prefix}-overview"
    widgets = dash["body"]["widgets"]
    titles = [w["properties"].get("title") for w in widgets]
    assert titles[:3] == ["Alarms", "Host (%)", "API requests, 5xx and latency"]
    assert "Slowest and most failing routes" in titles
    alarm_count = len(backend.find_resources("AWS::CloudWatch::Alarm"))
    assert len(widgets[0]["properties"]["alarms"]) == alarm_count
    queries = [w["properties"]["query"] for w in widgets if w["type"] == "log"]
    assert queries and all("filter msg = 'request'" in q for q in queries)
    # Vector and crawl rows appear only when their metrics are on.
    assert "Vector search" not in titles and "Crawl render worker" not in titles


def test_dashboard_adds_vector_rows_and_can_be_turned_off():
    from tsp.infra import VectorConfig

    on = Template.from_stack(
        AppStage(new_app(), "v", config=make_config(vector=VectorConfig(metrics=True))).backend
    )
    titles = [w["properties"].get("title") for w in _dashboard_body(on)["body"]["widgets"]]
    assert "Vector search" in titles

    off = Template.from_stack(AppStage(new_app(), "n", config=make_config(dashboard=False)).backend)
    off.resource_count_is("AWS::CloudWatch::Dashboard", 0)


def test_job_queue_metrics_add_env_permission_alarms_and_a_dashboard_row(backend):
    from tsp.infra import JobsConfig

    names = {e["Name"] for e in _api_container(backend)["Environment"]}
    assert "JOBS_METRICS" not in names  # off by default

    on = Template.from_stack(
        AppStage(
            new_app(),
            "j",
            config=make_config(jobs=JobsConfig(metrics=True, queue_alarm_minutes=20)),
        ).backend
    )
    env = {e["Name"]: e["Value"] for e in _api_container(on)["Environment"]}
    assert env["JOBS_METRICS"] == "cloudwatch"
    on.has_resource_properties(
        "AWS::IAM::Policy",
        {
            "PolicyDocument": {
                "Statement": Match.array_with(
                    [
                        Match.object_like(
                            {
                                "Action": "cloudwatch:PutMetricData",
                                "Condition": {"StringEquals": {"cloudwatch:namespace": "TSP/Jobs"}},
                            }
                        )
                    ]
                )
            }
        },
    )
    on.has_resource_properties(
        "AWS::CloudWatch::Alarm",
        {
            "Namespace": "TSP/Jobs",
            "MetricName": "QueueAgeSeconds",
            "Threshold": 1200,
            "Dimensions": [{"Name": "Queue", "Value": "default"}],
        },
    )
    on.has_resource_properties(
        "AWS::CloudWatch::Alarm", {"Namespace": "TSP/Jobs", "MetricName": "JobsDead"}
    )
    titles = [w["properties"].get("title") for w in _dashboard_body(on)["body"]["widgets"]]
    assert "Default job queue" in titles


def test_backups_stay_in_one_region_unless_dr_is_set(stage, backend):
    assert stage.dr is None
    buckets = backend.find_resources("AWS::S3::Bucket")
    assert not [b for b in buckets.values() if "ReplicationConfiguration" in b["Properties"]]
    backend.resource_count_is("AWS::Backup::BackupPlan", 0)


def test_dr_copies_postgres_backups_snapshots_and_dynamodb_to_a_second_region():
    from tsp.infra import DrConfig

    st = AppStage(
        new_app(), "d", config=make_config(dr=DrConfig(region="ap-south-2", retention_days=30))
    )
    assert st.dr is not None
    dr = Template.from_stack(st.dr)
    dr.has_resource_properties(
        "AWS::S3::Bucket",
        {
            "VersioningConfiguration": {"Status": "Enabled"},
            "LifecycleConfiguration": {
                "Rules": Match.array_with(
                    [Match.object_like({"NoncurrentVersionExpiration": {"NoncurrentDays": 30}})]
                )
            },
        },
    )
    dr.resource_count_is("AWS::Backup::BackupVault", 1)

    backend = Template.from_stack(st.backend)
    backend.has_resource_properties(
        "AWS::S3::Bucket",
        {
            "ReplicationConfiguration": {
                "Rules": [
                    Match.object_like(
                        {"DeleteMarkerReplication": {"Status": "Enabled"}, "Status": "Enabled"}
                    )
                ]
            }
        },
    )
    backend.has_resource_properties(
        "AWS::DLM::LifecyclePolicy",
        {
            "PolicyDetails": {
                "Schedules": [
                    Match.object_like(
                        {
                            "CrossRegionCopyRules": [
                                {
                                    "TargetRegion": "ap-south-2",
                                    "Encrypted": True,
                                    "CopyTags": True,
                                    "RetainRule": {"Interval": 30, "IntervalUnit": "DAYS"},
                                }
                            ]
                        }
                    )
                ]
            }
        },
    )
    backend.has_resource_properties(
        "AWS::Backup::BackupPlan",
        {
            "BackupPlan": {
                "BackupPlanRule": [
                    Match.object_like(
                        {
                            "Lifecycle": {"DeleteAfterDays": 7},
                            "CopyActions": [
                                Match.object_like({"Lifecycle": {"DeleteAfterDays": 30}})
                            ],
                        }
                    )
                ]
            }
        },
    )
    backend.resource_count_is("AWS::Backup::BackupSelection", 1)


def test_dr_copies_uploads_and_invoices_only_when_they_exist():
    from tsp.infra import DrConfig, PaymentsConfig, UploadsConfig

    st = AppStage(new_app(), "d", config=make_config(dr=DrConfig(region="ap-south-2")))
    assert st.dr is not None
    Template.from_stack(st.dr).resource_count_is("AWS::S3::Bucket", 1)

    cfg = make_config(
        dr=DrConfig(region="ap-south-2", retention_days=30),
        uploads=UploadsConfig(enabled=True),
        payments=PaymentsConfig(razorpay=True),
    )
    st = AppStage(new_app(), "e", config=cfg)
    assert st.dr is not None
    dr = Template.from_stack(st.dr)
    dr.resource_count_is("AWS::S3::Bucket", 3)
    for copy in ("backups", "uploads", "invoices"):
        dr.has_resource_properties(
            "AWS::S3::Bucket",
            {
                "BucketName": f"{cfg.prefix}-dr-{copy}-{cfg.account}",
                "VersioningConfiguration": {"Status": "Enabled"},
                "LifecycleConfiguration": {
                    "Rules": Match.array_with(
                        [Match.object_like({"NoncurrentVersionExpiration": {"NoncurrentDays": 30}})]
                    )
                },
            },
        )

    backend = Template.from_stack(st.backend)
    replicated = [
        b["Properties"]
        for b in backend.find_resources("AWS::S3::Bucket").values()
        if "ReplicationConfiguration" in b["Properties"]
    ]
    assert len(replicated) == 3  # pgBackRest, uploads and invoices
    for props in replicated:
        assert props["VersioningConfiguration"] == {"Status": "Enabled"}
        rule = props["ReplicationConfiguration"]["Rules"][0]
        assert rule["DeleteMarkerReplication"] == {"Status": "Enabled"}
    # Deleted uploads still leave the primary within a day.
    backend.has_resource_properties(
        "AWS::S3::Bucket",
        {
            "CorsConfiguration": Match.any_value(),
            "VersioningConfiguration": {"Status": "Enabled"},
            "LifecycleConfiguration": {
                "Rules": [
                    Match.object_like(
                        {
                            "NoncurrentVersionExpiration": {"NoncurrentDays": 1},
                            "ExpiredObjectDeleteMarker": True,
                        }
                    )
                ]
            },
        },
    )


def test_uploads_are_not_versioned_without_dr():
    from tsp.infra import UploadsConfig

    st = AppStage(new_app(), "u", config=make_config(uploads=UploadsConfig(enabled=True)))
    backend = Template.from_stack(st.backend)
    uploads = [
        b["Properties"]
        for b in backend.find_resources("AWS::S3::Bucket").values()
        if "CorsConfiguration" in b["Properties"]
    ]
    assert len(uploads) == 1
    assert "VersioningConfiguration" not in uploads[0]
    assert "ReplicationConfiguration" not in uploads[0]


def test_dr_region_must_differ_from_the_primary():
    from tsp.infra import DrConfig

    with pytest.raises(ValueError, match="dr.region must differ"):
        make_config(dr=DrConfig(region="ap-south-1"))


def test_bedrock_permission_follows_its_key(backend):
    def statements(template):
        return [
            s
            for policy in template.find_resources("AWS::IAM::Policy").values()
            for s in policy["Properties"]["PolicyDocument"]["Statement"]
            if s["Action"] == "bedrock:InvokeModel"
        ]

    assert statements(backend) == []
    config = make_config(ai=AiConfig(provider_keys=["BEDROCK_KEY"]))
    on = Template.from_stack(AppStage(new_app(), "b", config=config).backend)
    [statement] = statements(on)
    text = str(statement["Resource"])
    assert "foundation-model/amazon.titan-embed-*" in text and "cohere.embed-*" in text


def test_the_api_can_tell_a_missing_upload_from_a_forbidden_one():
    stage = AppStage(new_app(), "u", config=make_config(uploads=UploadsConfig(enabled=True)))
    backend = Template.from_stack(stage.backend)
    [bucket] = [k for k in backend.find_resources("AWS::S3::Bucket") if k.startswith("Uploads")]
    listing = {"Action": "s3:ListBucket", "Resource": {"Fn::GetAtt": [bucket, "Arn"]}}
    assert any(
        statement.items() >= listing.items()
        for policy in backend.find_resources("AWS::IAM::Policy").values()
        for statement in policy["Properties"]["PolicyDocument"]["Statement"]
    )
