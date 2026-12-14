"""CDK app: one stage per environment. Deploy one with ``cdk deploy 'prod/*'`` or ``'dev/*'``."""

import aws_cdk as cdk
from config.dev import dev
from config.prod import prod
from tsp.infra import AppStage, EnvConfig, new_app


def check_separate_accounts(configs: list[EnvConfig]) -> None:
    """Each environment owns its account: the GitHub OIDC provider exists once per account, and a
    mistake in dev must not reach prod data (docs/aws/11-multi-env.md)."""
    seen: dict[str, str] = {}
    for cfg in configs:
        if cfg.account in seen:
            raise ValueError(
                f"{cfg.name} and {seen[cfg.account]} are both set to account {cfg.account};"
                " give each environment its own AWS account"
            )
        seen[cfg.account] = cfg.name


def build(app: cdk.App) -> dict[str, AppStage]:
    configs = [prod(), dev()]
    check_separate_accounts(configs)
    return {cfg.name: AppStage(app, cfg.name, config=cfg) for cfg in configs}


if __name__ == "__main__":
    app = new_app()
    build(app)
    app.synth()
