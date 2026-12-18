"""The second region's half of disaster recovery (docs/aws/12-runbooks.md#lose-the-region).

``DrCopies`` holds what the primary region copies here: a bucket that the pgBackRest repository
replicates to, a vault for AWS Backup copies of the DynamoDB table, and, when those features are on,
buckets that customer uploads and invoices replicate to. The data volume's daily snapshots are
copied by the snapshot policy itself and need nothing here.
"""

from __future__ import annotations

from typing import Literal

import aws_cdk as cdk
import aws_cdk.aws_backup as backup
import aws_cdk.aws_s3 as s3
from constructs import Construct

from .config import EnvConfig

Copy = Literal["backups", "uploads", "invoices"]


def bucket_name(config: EnvConfig, copy: Copy = "backups") -> str:
    """A second-region bucket. Named, not referenced, so the primary region needs no
    cross-region lookup; the stage deploys this stack first."""
    return f"{config.prefix}-dr-{copy}-{config.account}"


def copies_uploads(config: EnvConfig) -> bool:
    return bool(config.dr.region and config.uploads.enabled)


def copies_invoices(config: EnvConfig) -> bool:
    return bool(config.dr.region and (config.payments.razorpay or config.payments.stripe))


def vault_name(config: EnvConfig) -> str:
    return f"{config.prefix}-dr"


def bucket(scope: Construct, config: EnvConfig, copy: Copy = "backups") -> s3.IBucket:
    """A second-region bucket, seen from a stack in the primary region."""
    return s3.Bucket.from_bucket_attributes(
        scope, "DrBucket", bucket_name=bucket_name(config, copy), region=config.dr.region
    )


def replication(scope: Construct, config: EnvConfig, copy: Copy) -> list[s3.ReplicationRule] | None:
    """Replication rules for a primary bucket, or None without ``dr.region``. Deletes are copied as
    delete markers, so the copy keeps a deleted or replaced file for ``dr.retention_days``. The
    source bucket must be versioned."""
    if not config.dr.region:
        return None
    return [
        s3.ReplicationRule(
            destination=bucket(scope, config, copy),
            priority=1,
            filter=s3.Filter(prefix=""),
            delete_marker_replication=True,
        )
    ]


def vault(scope: Construct, config: EnvConfig) -> backup.IBackupVault:
    """The second region's vault, seen from a stack in the primary region."""
    arn = (
        f"arn:{cdk.Aws.PARTITION}:backup:{config.dr.region}:{config.account}:"
        f"backup-vault:{vault_name(config)}"
    )
    return backup.BackupVault.from_backup_vault_arn(scope, "DrVault", arn)


class DrCopies(Construct):
    def __init__(self, scope: Construct, id: str, *, config: EnvConfig) -> None:
        super().__init__(scope, id)
        dr = config.dr
        days = cdk.Duration.days(dr.retention_days)
        # Replication keeps the newest copy of every file; a file pgBackRest expires or anyone
        # overwrites or deletes in the primary stays here as an older version for retention_days.
        self.bucket = self._copy("Backups", config, "backups", days)
        self.uploads = (
            self._copy("Uploads", config, "uploads", days) if copies_uploads(config) else None
        )
        self.invoices = (
            self._copy("Invoices", config, "invoices", days) if copies_invoices(config) else None
        )
        self.vault = backup.BackupVault(
            self,
            "Vault",
            backup_vault_name=vault_name(config),
            removal_policy=cdk.RemovalPolicy.RETAIN,
        )

    def _copy(self, id: str, config: EnvConfig, copy: Copy, days: cdk.Duration) -> s3.Bucket:
        return s3.Bucket(
            self,
            id,
            bucket_name=bucket_name(config, copy),
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            encryption=s3.BucketEncryption.S3_MANAGED,
            enforce_ssl=True,
            versioned=True,
            removal_policy=cdk.RemovalPolicy.RETAIN,
            lifecycle_rules=[
                s3.LifecycleRule(
                    noncurrent_version_expiration=days,
                    expired_object_delete_marker=True,
                    abort_incomplete_multipart_upload_after=cdk.Duration.days(7),
                )
            ],
        )
