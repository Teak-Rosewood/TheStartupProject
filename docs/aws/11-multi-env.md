# 11 · The dev environment

Production is the only environment deployed today. A dev environment is defined in code and synthesised next to prod on every `cdk synth`, so turning it on is account setup and one workflow change, not a refactor.

## What is in place
- `EnvConfig` describes one environment (account, region, domain, sizes, modes). It refuses a config whose host containers need more memory than the instance has.
- `AppStage(env_config)` builds the whole stack for one environment, its GitHub OIDC provider and roles included.
- `python/apps/infra/config/prod.py` and `config/dev.py` hold the two configs. `app.py` builds one stage for each and refuses to synthesise if both point at the same AWS account.
- Stages and resource names carry the environment name: stacks are `prod/tsp-prod-*` and `dev/tsp-dev-*` (CloudFormation names `prod-tsp-prod-backend`, `dev-tsp-dev-backend` and so on), and resources are named `tsp-prod-...` and `tsp-dev-...`.
- Every workflow names the stage it touches (`cdk deploy 'prod/*'`, `cdk diff 'prod/*'`), so the dev stage is synthesised and checked in CI but never deployed until a workflow deploys `dev/*`.

## How dev differs from prod

| Setting | prod | dev |
|---|---|---|
| Account | `CDK_DEFAULT_ACCOUNT` | `TSP_DEV_ACCOUNT` (placeholder `111111111111` until set) |
| Host | `t4g.small`, 40 GB data volume | `t4g.micro`, 10 GB data volume |
| Container memory (MiB) | API 512, Postgres 768, backup 128, Valkey 320 | API 320, Postgres 256, backup 128, Valkey 64 |
| Postgres `shared_buffers` | 192 MB | 64 MB (a quarter of the container's memory) |
| Backups | 4 weekly full backups, 7 daily snapshots | 1 weekly full backup, 3 daily snapshots |
| Log retention | 180 days | 14 days |
| Budget alarm | $50 | $25 |
| CloudFront price class | 200 | 100 |
| GitHub environment the deploy role trusts | `prod` | `dev` |
| Domain (CHANGE) | `app.example.com` | `dev.example.com` |
| Image tags | `TSP_IMAGE_TAG`, `TSP_PG_IMAGE_TAG` | `TSP_DEV_IMAGE_TAG`, `TSP_DEV_PG_IMAGE_TAG` |
| Origin header secret | `TSP_ORIGIN_VERIFY` | `TSP_DEV_ORIGIN_VERIFY` (its own value, never prod's) |

A `t4g.micro` has 1 GiB. `EnvConfig` leaves 256 MiB of every instance for the kernel, Docker and the ECS agent, and the dev limits above add up to the 768 MiB that remains. The sample API takes about 170 MiB once its modules are loaded, so 320 MiB leaves room for requests but not for heavy jobs. If dev runs crawls or batch work, move it to a `t4g.small` and raise the limits with it.

## Turning dev on
1. Create a second AWS account (AWS Organizations) and bootstrap it ([account setup](00-account-setup.md)). Keep it separate from prod: the GitHub OIDC provider exists once per account, and a mistake in dev must not reach prod data.
2. Set the values marked CHANGE in `config/dev.py`: the dev domain, the GitHub owner and repository, and the alarm email.
3. With credentials for the dev account, deploy the dev OIDC and registry stacks once from your machine: `TSP_DEV_ACCOUNT=<dev account id> npx aws-cdk@2 deploy 'dev/tsp-dev-oidc' 'dev/tsp-dev-registry'`.
4. Create a GitHub environment `dev` with the variables `AWS_ACCOUNT_ID` (the dev account) and `AWS_DEPLOY_ROLE_ARN` (the `DeployRoleArn` output of the dev OIDC stack), and the secret `TSP_DEV_ORIGIN_VERIFY` (`openssl rand -hex 24`).
5. Change `deploy.yml`: pushes to `master` deploy `dev/*` in the `dev` environment; version tags (with approval) deploy `prod/*`. In the dev job, set `TSP_DEV_ACCOUNT` from the environment's `AWS_ACCOUNT_ID`, push images to `tsp-dev-api` and `tsp-dev-postgres`, and pass their tags as `TSP_DEV_IMAGE_TAG` and `TSP_DEV_PG_IMAGE_TAG`.

Because accounts are separate, a mistake in dev cannot touch prod data, and the prod bill stays clean. Expect a second idle bill of roughly the host, volume and public IP (about $15 to $20 a month), which is why it is not deployed yet.
