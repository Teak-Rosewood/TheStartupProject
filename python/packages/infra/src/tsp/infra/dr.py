"""The second region's half of disaster recovery (docs/aws/12-runbooks.md#lose-the-region).

``DrCopies`` holds what the primary region copies here: a bucket that the pgBackRest repository
replicates to and a vault for AWS Backup copies of the DynamoDB table. The data volume's daily
snapshots are copied by the snapshot policy itself and need nothing here.
"""

from __future__ import annotations

import aws_cdk as cdk
import aws_cdk.aws_backup as backup
import aws_cdk.aws_s3 as s3
from constructs import Construct

from .config import EnvConfig


def bucket_name(config: EnvConfig) -> str:
    """The second region's bucket. Named, not referenced, so the primary region needs no
    cross-region lookup; the stage deploys this stack first."""
    return f"{config.prefix}-dr-backups-{config.account}"


def vault_name(config: EnvConfig) -> str:
    return f"{config.prefix}-dr"


def bucket(scope: Construct, config: EnvConfig) -> s3.IBucket:
    """The second region's bucket, seen from a stack in the primary region."""
    return s3.Bucket.from_bucket_attributes(
        scope, "DrBucket", bucket_name=bucket_name(config), region=config.dr.region
    )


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
        self.bucket = s3.Bucket(
            self,
            "Backups",
            bucket_name=bucket_name(config),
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
        self.vault = backup.BackupVault(
            self,
            "Vault",
            backup_vault_name=vault_name(config),
            removal_policy=cdk.RemovalPolicy.RETAIN,
        )
