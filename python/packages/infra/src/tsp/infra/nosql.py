"""DynamoDB table for key-based data. On-demand billing: $0 idle, no capacity planning."""

from __future__ import annotations

import aws_cdk as cdk
import aws_cdk.aws_backup as backup
import aws_cdk.aws_dynamodb as dynamodb
from constructs import Construct

from . import dr as dr_copies
from .config import EnvConfig


class Store(Construct):
    def __init__(self, scope: Construct, id: str, *, config: EnvConfig) -> None:
        super().__init__(scope, id)
        self.table = dynamodb.Table(
            self,
            "Table",
            table_name=f"{config.prefix}-app",
            partition_key=dynamodb.Attribute(name="pk", type=dynamodb.AttributeType.STRING),
            sort_key=dynamodb.Attribute(name="sk", type=dynamodb.AttributeType.STRING),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            point_in_time_recovery_specification=dynamodb.PointInTimeRecoverySpecification(
                point_in_time_recovery_enabled=True
            ),
            time_to_live_attribute="expires_at",
            deletion_protection=True,
            removal_policy=cdk.RemovalPolicy.RETAIN,
        )
        dr = config.dr
        if dr.region is None:
            return
        # Point-in-time recovery stays in this region. A daily AWS Backup of the table is kept
        # here for a week and copied to the second region's vault for dr.retention_days.
        plan = backup.BackupPlan(
            self,
            "DrPlan",
            backup_plan_name=f"{config.prefix}-dr",
            backup_plan_rules=[
                backup.BackupPlanRule(
                    rule_name="daily",
                    backup_vault=backup.BackupVault(
                        self,
                        "Vault",
                        backup_vault_name=f"{config.prefix}-backups",
                        removal_policy=cdk.RemovalPolicy.RETAIN,
                    ),
                    schedule_expression=cdk.aws_events.Schedule.cron(hour="4", minute="0"),
                    delete_after=cdk.Duration.days(7),
                    copy_actions=[
                        backup.BackupPlanCopyActionProps(
                            destination_backup_vault=dr_copies.vault(self, config),
                            delete_after=cdk.Duration.days(dr.retention_days),
                        )
                    ],
                )
            ],
        )
        plan.add_selection(
            "Table", resources=[backup.BackupResource.from_dynamo_db_table(self.table)]
        )
