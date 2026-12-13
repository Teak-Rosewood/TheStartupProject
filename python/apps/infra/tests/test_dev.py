import app as cdk_app
import pytest
from aws_cdk.assertions import Match, Template
from config.dev import dev
from config.prod import prod
from tsp.infra import AppStage, enable_checks, new_app


@pytest.fixture(scope="module")
def stages() -> dict[str, AppStage]:
    return cdk_app.build(new_app())


def test_app_synthesizes_dev_next_to_prod(stages):
    assert set(stages) == {"prod", "dev"}
    paths = {child.node.path for st in stages.values() for child in st.node.children}
    assert {"prod/tsp-prod-backend", "dev/tsp-dev-backend", "dev/tsp-dev-edge"} <= paths
    assert stages["prod"].account != stages["dev"].account


def test_dev_is_small_and_keeps_little(stages):
    cfg = dev()
    assert cfg.compute.instance_type == "t4g.micro"
    assert cfg.database.mode == "host"
    backend = Template.from_stack(stages["dev"].backend)
    backend.has_resource_properties(
        "AWS::EC2::LaunchTemplate",
        {"LaunchTemplateData": Match.object_like({"InstanceType": "t4g.micro"})},
    )
    backend.has_resource_properties(
        "AWS::DLM::LifecyclePolicy",
        {
            "PolicyDetails": Match.object_like(
                {"Schedules": [Match.object_like({"RetainRule": {"Count": 3}})]}
            )
        },
    )
    blob = str(backend.find_resources("AWS::ECS::TaskDefinition"))
    assert "PGBACKREST_REPO1_RETENTION_FULL" in blob and "shared_buffers=64MB" in blob
    groups = backend.find_resources("AWS::Logs::LogGroup")
    assert groups and all(g["Properties"]["RetentionInDays"] == 14 for g in groups.values())


def test_prod_settings_are_unchanged(stages):
    backend = Template.from_stack(stages["prod"].backend)
    backend.has_resource_properties(
        "AWS::DLM::LifecyclePolicy",
        {
            "PolicyDetails": Match.object_like(
                {"Schedules": [Match.object_like({"RetainRule": {"Count": 7}})]}
            )
        },
    )
    assert "shared_buffers=192MB" in str(backend.find_resources("AWS::ECS::TaskDefinition"))


def test_dev_deploy_role_trusts_only_the_dev_github_environment(stages):
    oidc = Template.from_stack(stages["dev"].oidc)
    roles = oidc.find_resources("AWS::IAM::Role")
    deploy = next(r for r in roles.values() if r["Properties"]["RoleName"] == "tsp-dev-gha-deploy")
    subjects = str(deploy["Properties"]["AssumeRolePolicyDocument"])
    assert ":environment:dev" in subjects and ":environment:prod" not in subjects


def test_dev_uses_its_own_secret_and_image_tags(monkeypatch):
    monkeypatch.setenv("TSP_ORIGIN_VERIFY", "p" * 32)
    monkeypatch.setenv("TSP_IMAGE_TAG", "prod-sha")
    monkeypatch.setenv("TSP_DEV_ORIGIN_VERIFY", "d" * 32)
    monkeypatch.setenv("TSP_DEV_IMAGE_TAG", "dev-sha")
    assert dev().origin_verify_secret == "d" * 32 and dev().image_tag == "dev-sha"
    assert prod().image_tag == "prod-sha"


def test_dev_and_prod_cannot_share_an_account(monkeypatch):
    monkeypatch.setenv("CDK_DEFAULT_ACCOUNT", "123456789012")
    monkeypatch.setenv("TSP_DEV_ACCOUNT", "123456789012")
    with pytest.raises(ValueError, match="own AWS account"):
        cdk_app.build(new_app())


def test_dev_passes_the_security_checks():
    app = new_app()
    AppStage(app, "dev", config=dev())
    enable_checks(app)
    app.synth()
