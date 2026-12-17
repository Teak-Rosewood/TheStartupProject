"""Workflows and docs read deployed stacks by their CloudFormation name. A stack inside a stage is
named after the stage too (``prod-tsp-prod-backend``, not ``tsp-prod-backend``), so a lookup by the
construct id fails on the first real deploy. These tests read every lookup and check it against
the synthesized app."""

import re
from pathlib import Path

import aws_cdk as cdk
import pytest
from aws_cdk.assertions import Template
from config.prod import prod
from tsp.infra import AppStage, DrConfig, new_app

ROOT = Path(__file__).resolve().parents[4]
SOURCES = [
    *sorted((ROOT / ".github" / "workflows").glob("*.yml")),
    *sorted((ROOT / "docs").rglob("*.md")),
]

# `aws cloudformation describe-stacks [--region R] --stack-name NAME --query ...`. The output keys it
# reads are inline (OutputKey=='Key') or go through a helper (`$(out Key)`, as deploy.yml does).
LOOKUP = re.compile(r"describe-stacks(?P<args>(?:\s+(?:\\\n\s*)?--[a-z-]+\s+\S+)+)")
ARG = re.compile(r"--(?P<flag>[a-z-]+)\s+(?P<value>[^\s\\]+)")
OUTPUT_KEY = re.compile(r"OutputKey=='(\w+)'")
HELPER = re.compile(r"(\w+)\(\)\s*\{\s*aws cloudformation describe-stacks")


def lookups() -> list[tuple[str, str, str | None, set[str]]]:
    """(source, stack name, region or None, output keys read) for every lookup in the repo."""
    found = []
    for path in SOURCES:
        text = path.read_text()
        for m in LOOKUP.finditer(text):
            args = {a["flag"]: a["value"] for a in ARG.finditer(m["args"])}
            if "stack-name" not in args:
                continue
            keys = set(OUTPUT_KEY.findall(m.group(0)))
            line = text[: m.start()].rsplit("\n", 1)[-1]
            helper = HELPER.search(line + m.group(0))
            if helper:  # out() { ... OutputKey=='$1' ... }: collect every `$(out Key)` in the file
                keys.discard("$1")
                keys |= set(re.findall(rf"\$\({helper[1]}\s+(\w+)\)", text))
            keys = {k for k in keys if not k.startswith("$")}
            found.append(
                (str(path.relative_to(ROOT)), args["stack-name"], args.get("region"), keys)
            )
    return found


@pytest.fixture(scope="module")
def prod_stacks() -> dict[str, cdk.Stack]:
    # With the second region on, so the drill's lookup of the <prefix>-dr stack is checked too.
    config = prod().model_copy(update={"dr": DrConfig(region="ap-south-2")})
    stage = AppStage(new_app(), "prod", config=config)
    return {c.stack_name: c for c in stage.node.children if isinstance(c, cdk.Stack)}


def test_the_lookups_are_found():
    sources = {src for src, *_ in lookups()}
    assert {
        ".github/workflows/deploy.yml",
        ".github/workflows/backup-drill.yml",
        "docs/modules/accounts-admin.md",
    } <= sources


def test_stack_names_are_the_deployed_cloudformation_names(prod_stacks):
    assert "prod-tsp-prod-backend" in prod_stacks  # the stage name comes first
    for src, name, region, keys in lookups():
        assert name in prod_stacks, f"{src}: no stack is deployed as {name!r}"
        stack = prod_stacks[name]
        if region is not None and "$" not in region:  # a variable names the second region
            assert region == stack.region, f"{src}: {name} lives in {stack.region}, not {region}"
        outputs = set(Template.from_stack(stack).find_outputs("*"))
        assert keys <= outputs, f"{src}: {name} has no output {sorted(keys - outputs)}"


def test_backend_lookups_without_a_region_use_the_primary_region(prod_stacks):
    # The workflows' AWS credentials are set for ap-south-1; only the edge stack needs --region.
    for src, name, region, _ in lookups():
        if region is None:
            assert prod_stacks[name].region == prod().region, src


def test_outputs_the_docs_name_have_their_plain_keys(prod_stacks):
    # docs/aws/09 and 11 send people to the OIDC stack's role outputs by these names.
    oidc = Template.from_stack(prod_stacks["prod-tsp-prod-oidc"]).find_outputs("*")
    assert {"DiffRoleArn", "DeployRoleArn", "DrillRoleArn"} <= set(oidc)
    edge = Template.from_stack(prod_stacks["prod-tsp-prod-edge"]).find_outputs("*")
    assert {"DistributionDomain", "DistributionId", "CertificateArn"} <= set(edge)
