# 02 · Compute

## One host, managed by ECS
A single `t4g.small` (Graviton, arm64, 2 vCPU, 2 GB) runs the ECS agent and three tasks: `api`, `postgres`, `valkey`. ECS gives you:

- restart on crash, health checks, and a deployment circuit breaker that rolls back a failed API release automatically;
- secrets injected from Secrets Manager into containers, with an IAM role per task;
- logs shipped to CloudWatch;
- the same task definitions later behind a load balancer, on more hosts, or on Fargate.

Build images for **arm64** (`linux/arm64`) so they run on Graviton; CI builds natively on an arm64 runner.

Size guide: 2 GB is enough for a small API plus a small Postgres and Valkey. If memory pressure alarms fire, move to `t4g.medium` (a config value, a short restart) or start the move to RDS.

## The sample worker
The sample worker ([`python/apps/worker`](../../python/apps/worker/README.md)) can run as a second service on the host, on the API's database. It is off by default. Turn it on in `python/apps/infra/config/`:

```python
config = EnvConfig(
    ...,
    compute=ComputeConfig(instance_type="t4g.medium"),
    worker=WorkerConfig(enabled=True, org_id="<the organization whose content the jobs use>"),
)
```

The next deploy then:
- creates the `<prefix>-worker` image repository, a private S3 bucket for generated and raw source files, and the `<prefix>-worker` service (`tsp-worker run`, no open port);
- has the API create the tables of `tsp.sources`, `tsp.trends` and `tsp.graph` when it starts (`TSP_MIGRATE_EXTRA_MODULES`);
- connects the worker as the API's ordinary database role, with the API's email settings, because both deliver queued email.

A `t4g.small` has no room for it beside Postgres and Valkey, and synth says so: use a `t4g.medium`, or move the database and cache off the host.

Before you turn it on, note that the `tsp.sources` and `tsp.trends` tables have no row-level security ([status](../status.md)).

To load the sample source and topics once, run its task with another command. Use the cluster name from the `ClusterName` output:

```bash
TASK=$(aws ecs describe-services --cluster <prefix>-cluster --services <prefix>-worker \
  --query 'services[0].taskDefinition' --output text)
aws ecs run-task --cluster <prefix>-cluster --task-definition "$TASK" \
  --overrides '{"containerOverrides":[{"name":"main","command":["tsp-worker","seed"]}]}'
```

The host needs room for that second task while the service is running, 384 MiB by default.

To stop the worker, set `desired_count=0` and keep `enabled=True`. Setting `enabled=False` again removes the service, and its tables stay in the database with nothing to migrate them.

## The data volume
Postgres data lives on its own EBS volume mounted at `/data`. It outlives the instance (`RemovalPolicy.RETAIN`).

Because an EBS volume exists in one Availability Zone, the Auto Scaling group is pinned to **one AZ** at stage 0. On instance start, user-data does this in order:
1. associate the Elastic IP with the new instance;
2. attach `/data` (waiting for detach from the old instance if it is still shutting down);
3. mount it, then start the ECS agent.

If the host dies, the ASG launches a replacement that re-attaches the same volume and IP. Expect a few minutes of downtime. See [runbooks](12-runbooks.md).

## Two rules that must never be broken
1. The Postgres service uses `minimumHealthyPercent=0` and `maximumPercent=100`. During a deploy ECS stops the old Postgres before starting the new one. Two Postgres processes on one data directory corrupt it.
2. The API task is allowed to run two copies briefly (`maximumPercent=200`) only when there is a load balancer. Without it, the API also stops-then-starts so the host port is free.

## Updating the host
The ASG uses the ECS-optimized Amazon Linux AMI from the SSM public parameter. A new AMI is picked up when you run a deploy with the instance refresh option; data and IP are preserved by the same flow as a failure.
