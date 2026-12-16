# 10 · Scaling playbook

Each stage is a config change in `python/apps/infra/config/prod.py` plus a deploy. The code path for every stage is built and tested (synth) from the start, so moving up is never a rewrite.

| Stage | Move when | Config | What changes |
|---|---|---|---|
| 0 | — | defaults | one host runs api + postgres + valkey |
| 1 | DB CPU or memory alarms, swap use, or before a second host | `database.mode="rds"`, `cache.mode="elasticache"` | managed database and cache in isolated subnets; the API receives the new `DB_*` secrets and `CACHE_URL` automatically; application code is unchanged |
| 2 | host CPU above 60% sustained, or you need zero-downtime deploys | `compute.load_balancer=True` | internal ALB, CloudFront VPC origin (origin no longer public), multi-AZ auto scaling group with 2 or more hosts, target-tracking autoscaling. Requires stage 1 first, because Postgres cannot stay on a host that may be replaced or duplicated |
| 3 | revenue or a team | deploy the `dev` stage | separate dev AWS account, see [multi-env](11-multi-env.md) |
| 4 | high availability or read-heavy load | `database.mode="aurora"`, Multi-AZ, optional Fargate for services | Aurora cluster; see the RDS vs Aurora table |

## Signals to watch
- Host: CPU, memory (CloudWatch agent), disk, network credits for burstable `t4g` (credit balance hitting 0 means you have outgrown it).
- Database: connections, CPU, free memory, replication lag, storage.
- Edge: CloudFront 4xx/5xx rates, origin latency.
- Money: Budgets and Cost Explorer grouped by service.
- Jobs: the default queue's age (`jobs.metrics`). An alarm that keeps firing while jobs run inside the API means the worker needs its own service (`TSP_JOBS_INLINE=0`).

## Load test before each stage
Run `python -m tsp_api.loadtest` against a stack you own, never anyone else's, before launch and before each stage above. A fixed number of clients send requests back to back for a set time, each picking a route by its weight, and the report gives requests, errors, requests per second and p50, p95 and p99 latency for each route. With `--max-p95-ms` or `--max-error-rate` the exit code is 1 when a limit is broken, so it can run in CI against staging.

```
python -m tsp_api.loadtest https://staging.example.com \
    --get /api/health:3 --get /api/public/cms/stories:1 \
    --clients 50 --seconds 60 --max-p95-ms 500 --max-error-rate 0.01
```

- `--get PATH[:WEIGHT]` and `--post PATH[:WEIGHT]` (with `--body` JSON) add routes; with none it calls `/api/health`.
- Signed-in routes take a bearer token from `LOADTEST_TOKEN` (or the variable `--token-env` names). Use a test account's token: sign-in itself is Cognito's hosted page, which the tool does not load, so it tests the routes behind it.
- 5xx answers, 429s, timeouts and refused connections count as errors. A run of 429s means the rate limits, not the stack, are the bottleneck: test from several addresses or raise the limits on staging.
- Clients are capped at 500 and the run at an hour. `--json` prints the report as JSON.

## Cheaper while you stay small
- 1-year Compute Savings Plan on the host once usage is stable.
- Smaller log retention, ECR lifecycle rules.
- Keep one public IPv4. Avoid NAT gateways and interface endpoints until you need them.
