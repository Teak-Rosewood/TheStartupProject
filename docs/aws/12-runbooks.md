# 12 · Runbooks

## Roll back a bad deploy
1. Open the Actions tab → *Deploy* → *Run workflow* with the previous good `image_tag`.
2. If the cause was a migration, restore data only if the migration destroyed something (see below). Otherwise ship a forward fix.

## Shell access to the host
```bash
aws ssm start-session --target <instance-id> --region ap-south-1
```
There is no SSH and no open port 22.

## Host died or was replaced
The ASG starts a new instance that attaches `/data`, takes over the Elastic IP, and starts the ECS tasks. Expect a few minutes of downtime. Check:
```bash
aws ecs describe-services --cluster <cluster> --services api postgres valkey
```
If `/data` did not attach (for example the old instance is stuck), detach it manually in the EC2 console and let the new instance retry.

## Restore the database (point in time)
1. Stop the API service (set desired count 0) so nothing writes.
2. Stop the Postgres service.
3. Run the restore task with the target time: `tsp-db restore --time "2026-01-31 14:05:00+00"` (wraps `pgBackRest restore --type=time`).
4. Start Postgres, check, then start the API.
Always restore into a *new* data directory first when unsure, and compare.

## Lose the region
This works only if `dr.region` was set before the outage, for example `EnvConfig(dr=DrConfig(region="ap-south-2"))` (Hyderabad keeps the data in India). That adds a `<prefix>-dr` stack in the second region, deployed before the backend, and copies these there:

- **Postgres**: the pgBackRest bucket replicates to `<prefix>-dr-backups-<account>`, every base backup and WAL file, usually within minutes (S3 gives no time guarantee without Replication Time Control). A file that is expired, overwritten or deleted in the primary stays in the copy for `dr.retention_days` (default 35).
- **Data volume**: each daily snapshot is copied and kept `dr.retention_days`.
- **DynamoDB**: a daily AWS Backup at 04:00 UTC, kept a week in the primary and copied to the `<prefix>-dr` vault for `dr.retention_days`. Up to a day of DynamoDB writes can be lost; point-in-time recovery stays in the primary only.
- **Customer uploads** (when `uploads.enabled`): the uploads bucket replicates to `<prefix>-dr-uploads-<account>`. Replication needs versioning, so the uploads bucket becomes versioned; a deleted or replaced upload stays there one more day and in the copy for `dr.retention_days`, which keeps the [retention schedule](../legal/data-retention.md) true. S3 lets you suspend versioning later but not turn it off.
- **Invoices** (when Razorpay or Stripe is on): the invoices bucket replicates to `<prefix>-dr-invoices-<account>`.

Turning it on copies files written from then on, so the Postgres copy can be restored alone after the next Sunday full backup. Uploads and invoices written before that stay in the primary only: copy them once with an S3 Batch Replication job per bucket (S3 console → the bucket → **Management** → **Replication rules** → **Create Batch Operations job**, see [replicating existing objects](https://docs.aws.amazon.com/AmazonS3/latest/userguide/s3-batch-replication-batch.html)). Check it with the drill below.

Not copied: Cognito user pools (AWS has no backup for them), exports and the vector bucket. People who sign in with Google or Apple get an account in the new pool when they next sign in; email and password users have to reset their password after you import them ([Cognito user import](https://docs.aws.amazon.com/cognito/latest/developerguide/cognito-user-pools-using-import-tool.html)).

Steps, once AWS confirms a regional outage that will last longer than you can be down (this takes hours):
1. Copy the environment config, set `region` to the second region and `dr.region` to `None` (or to a third region), and deploy the OIDC, registry and backend stacks there. Push the images to the new registry first.
2. Stop the API (desired count 0) and the Postgres service, then restore from the copy into the empty data directory:
   ```bash
   pgbackrest restore --repo1-s3-bucket=<prefix>-dr-backups-<account> \
     --repo1-s3-region=ap-south-2 --repo1-s3-endpoint=s3.ap-south-2.amazonaws.com
   ```
   Add `--type=time --target="..."` to stop at a moment before the outage.
3. Start Postgres. The restored database keeps the old role passwords, so set the owner and app role passwords to the new stack's secrets (as in *Rotate secrets*), then start the API.
4. Restore the newest DynamoDB recovery point from the `<prefix>-dr` vault to a table named `<prefix>-app-restored` (`aws backup start-restore-job`), then copy its items into `<prefix>-app`:
   ```python
   import boto3
   ddb = boto3.resource("dynamodb", region_name="ap-south-2")
   src, dst = ddb.Table("tsp-prod-app-restored"), ddb.Table("tsp-prod-app")
   with dst.batch_writer() as out:
       for page in src.meta.client.get_paginator("scan").paginate(TableName=src.name):
           for item in page["Items"]:
               out.put_item(Item=boto3.dynamodb.types.TypeDeserializer().deserialize({"M": item}))
   ```
5. Copy uploads and invoices into the new stack's buckets (their names are in the backend stack's resources):
   ```bash
   aws s3 sync s3://<prefix>-dr-uploads-<account> s3://<new uploads bucket> --region ap-south-2
   aws s3 sync s3://<prefix>-dr-invoices-<account> s3://<new invoices bucket> --region ap-south-2
   ```
6. Point the edge stack at the new backend (redeploy it) and check sign-in, a page load, an upload, an invoice download and an AI call.

**Rehearse it.** The *backup-drill* workflow restores the second region's copy every January 5 once the `TSP_DR_REGION` repository variable names that region, and on demand with *Run workflow* → copy `second-region`. A failed drill opens an issue.

## Postgres volume full
Alarm at 80%. Increase the volume size in config and deploy (EBS grows online; run `resize2fs`/`xfs_growfs` through the documented SSM command), then find the cause (WAL not archiving fills the disk first).

## Rotate secrets
- Database password: update the `HostSecret` in Secrets Manager, change the role password inside Postgres (`ALTER ROLE ... PASSWORD`), then force a new ECS deployment of the API.
- Origin-verify header: set a new `TSP_ORIGIN_VERIFY` GitHub secret (`openssl rand -hex 24`) and redeploy; CloudFront and the API container pick it up in the same deploy.
- Google/Apple client secrets: update the Secrets Manager secret and redeploy the backend stack.

## Cost spike
Check Cost Explorer grouped by service and usage type: public IPv4, data transfer, CloudWatch logs, and SES/SMS are the usual causes. Cost Anomaly Detection also emails you.
