"""Alarms (SNS email), the monthly budget, and the API's tracing settings. See docs/aws/08."""

from __future__ import annotations

import aws_cdk as cdk
import aws_cdk.aws_budgets as budgets
import aws_cdk.aws_cloudwatch as cloudwatch
import aws_cdk.aws_cloudwatch_actions as actions
import aws_cdk.aws_ecs as ecs
import aws_cdk.aws_secretsmanager as secretsmanager
import aws_cdk.aws_sns as sns
import aws_cdk.aws_sns_subscriptions as subs
from constructs import Construct

from .config import EnvConfig


def _alarm(
    scope: Construct,
    id: str,
    metric: cloudwatch.IMetric,
    *,
    threshold: float,
    description: str,
    topic: sns.ITopic,
    periods: int = 3,
    missing: cloudwatch.TreatMissingData | None = None,
) -> cloudwatch.Alarm:
    alarm = cloudwatch.Alarm(
        scope,
        id,
        metric=metric,
        threshold=threshold,
        evaluation_periods=periods,
        comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_THRESHOLD,
        treat_missing_data=missing or cloudwatch.TreatMissingData.NOT_BREACHING,
        alarm_description=description,
    )
    alarm.add_alarm_action(actions.SnsAction(topic))
    return alarm


class Alarms(Construct):
    """Host health, capacity and cost alarms for the request path (ap-south-1)."""

    def __init__(self, scope: Construct, id: str, *, config: EnvConfig, asg_name: str) -> None:
        super().__init__(scope, id)
        self.topic = sns.Topic(
            self, "Topic", topic_name=f"{config.prefix}-alarms", enforce_ssl=True
        )
        self.topic.add_subscription(subs.EmailSubscription(config.alarm_email))

        five_min = cdk.Duration.minutes(5)
        asg_dim = {"AutoScalingGroupName": asg_name}
        _alarm(
            self,
            "StatusCheck",
            cloudwatch.Metric(
                namespace="AWS/EC2",
                metric_name="StatusCheckFailed",
                dimensions_map=asg_dim,
                statistic="Maximum",
                period=cdk.Duration.minutes(1),
            ),
            threshold=0,
            periods=2,
            topic=self.topic,
            description="EC2 status check failing: the host is unhealthy (the group replaces it)",
        )
        _alarm(
            self,
            "Cpu",
            cloudwatch.Metric(
                namespace="AWS/EC2",
                metric_name="CPUUtilization",
                dimensions_map=asg_dim,
                statistic="Average",
                period=five_min,
            ),
            threshold=80,
            periods=3,
            topic=self.topic,
            description="CPU above 80% for 15 minutes: time to scale (docs/aws/10)",
        )
        _alarm(
            self,
            "Disk",
            cloudwatch.Metric(
                namespace="TSP/Host",
                metric_name="disk_used_percent",
                dimensions_map={"path": "/data"},
                statistic="Maximum",
                period=five_min,
            ),
            threshold=80,
            periods=2,
            topic=self.topic,
            description="/data above 80%: Postgres will run out of space",
        )
        _alarm(
            self,
            "Memory",
            cloudwatch.Metric(
                namespace="TSP/Host",
                metric_name="mem_used_percent",
                statistic="Maximum",
                period=five_min,
            ),
            threshold=90,
            periods=3,
            topic=self.topic,
            description="Host memory above 90%: move to a bigger instance or to RDS",
        )

        if config.crawl.render == "fargate":
            self._crawl_alarms(config)
        if config.vector.metrics:
            self._vector_alarms(config)

        budgets.CfnBudget(
            self,
            "Budget",
            budget=budgets.CfnBudget.BudgetDataProperty(
                budget_name=f"{config.prefix}-monthly",
                budget_type="COST",
                time_unit="MONTHLY",
                budget_limit=budgets.CfnBudget.SpendProperty(amount=config.budget_usd, unit="USD"),
            ),
            notifications_with_subscribers=[
                budgets.CfnBudget.NotificationWithSubscribersProperty(
                    notification=budgets.CfnBudget.NotificationProperty(
                        notification_type=kind,
                        comparison_operator="GREATER_THAN",
                        threshold=pct,
                        threshold_type="PERCENTAGE",
                    ),
                    subscribers=[
                        budgets.CfnBudget.SubscriberProperty(
                            subscription_type="EMAIL", address=config.alarm_email
                        )
                    ],
                )
                for kind, pct in (
                    ("ACTUAL", 50),
                    ("ACTUAL", 80),
                    ("ACTUAL", 100),
                    ("FORECASTED", 100),
                )
            ],
        )

    def _crawl_alarms(self, config: EnvConfig) -> None:
        """Browser render worker, from the metrics the API's ``crawl.render_scale`` job publishes."""

        def metric(name: str, stat: str) -> cloudwatch.Metric:
            return cloudwatch.Metric(
                namespace="TSP/Crawl",
                metric_name=name,
                statistic=stat,
                period=cdk.Duration.minutes(5),
            )

        _alarm(
            self,
            "CrawlRenderQueueAge",
            metric("RenderQueueAgeSeconds", "Maximum"),
            threshold=config.crawl.render_queue_alarm_minutes * 60,
            periods=2,
            topic=self.topic,
            description="Pages have waited for the render worker too long: it is not starting "
            "(Spot capacity, task failing at start) or not keeping up. See docs/modules/crawl.md",
        )
        _alarm(
            self,
            "CrawlRenderFailures",
            metric("RenderJobsDead", "Maximum"),
            threshold=0,
            periods=1,
            topic=self.topic,
            description="Render jobs died after all retries in the last 24 hours: pages that need "
            "a browser are not being crawled. Check the render worker logs",
        )
        _alarm(
            self,
            "CrawlRenderStartFailures",
            metric("RenderStartFailures", "Sum"),
            threshold=2,
            periods=3,
            topic=self.topic,
            description="The API could not start the render task (ecs:RunTask failing or no capacity)",
        )

    def _vector_alarms(self, config: EnvConfig) -> None:
        """Vector search, from the metrics the API sends (``VECTOR_METRICS=cloudwatch``)."""

        def metric(name: str, stat: str) -> cloudwatch.Metric:
            return cloudwatch.Metric(
                namespace="TSP/Vector",
                metric_name=name,
                statistic=stat,
                period=cdk.Duration.minutes(5),
            )

        _alarm(
            self,
            "VectorSearchLatency",
            metric("SearchLatency", "p95"),
            threshold=config.vector.search_p95_alarm_ms,
            periods=3,
            topic=self.topic,
            description="Vector search p95 latency has been high for 15 minutes: the embedding model "
            "is slow or the index needs tuning. See docs/modules/vector.md",
        )
        _alarm(
            self,
            "VectorIngestQueueAge",
            metric("IngestQueueAgeSeconds", "Maximum"),
            threshold=config.vector.ingest_queue_alarm_minutes * 60,
            periods=2,
            topic=self.topic,
            description="Documents have waited too long to be indexed: the job worker is stopped "
            "or the embedding model is failing. See docs/modules/vector.md",
        )
        _alarm(
            self,
            "VectorIngestFailures",
            metric("IngestJobsDead", "Maximum"),
            threshold=0,
            periods=1,
            topic=self.topic,
            description="Indexing jobs died after all retries in the last 24 hours: some documents "
            "are not searchable. Check the API logs for vector.ingest",
        )


class EdgeAlarms(Construct):
    """CloudFront error alarm. CloudFront metrics live in us-east-1, so this has its own topic."""

    def __init__(
        self, scope: Construct, id: str, *, config: EnvConfig, distribution_id: str
    ) -> None:
        super().__init__(scope, id)
        topic = sns.Topic(
            self, "Topic", topic_name=f"{config.prefix}-edge-alarms", enforce_ssl=True
        )
        topic.add_subscription(subs.EmailSubscription(config.alarm_email))
        _alarm(
            self,
            "Errors5xx",
            cloudwatch.Metric(
                namespace="AWS/CloudFront",
                metric_name="5xxErrorRate",
                dimensions_map={"DistributionId": distribution_id, "Region": "Global"},
                statistic="Average",
                period=cdk.Duration.minutes(5),
            ),
            threshold=5,
            periods=3,
            topic=topic,
            description="CloudFront 5xx rate above 5% for 15 minutes: users are seeing errors",
        )


class Telemetry(Construct):
    """Environment variables and secrets that turn on tracing and the error tracker in the API.
    Only created when ``config.telemetry`` turns something on, so the default templates stay
    exactly as they were."""

    def __init__(self, scope: Construct, id: str, *, config: EnvConfig) -> None:
        super().__init__(scope, id)
        t = config.telemetry
        self.environment: dict[str, str] = {}
        self.secrets: dict[str, ecs.Secret] = {}
        if t.tracing:
            assert t.otlp_endpoint  # checked by TelemetryConfig
            self.environment.update(
                TSP_TRACING="otlp",
                OTEL_EXPORTER_OTLP_ENDPOINT=t.otlp_endpoint,
                OTEL_SERVICE_NAME=f"{config.prefix}-api",
                TSP_TRACE_SAMPLE_RATIO=str(t.sample_ratio),
            )
            if t.otlp_headers_secret:
                sec = secretsmanager.Secret.from_secret_name_v2(
                    self, "Otlp", f"/{config.prefix}/observability/otlp"
                )
                self.secrets["OTEL_EXPORTER_OTLP_HEADERS"] = ecs.Secret.from_secrets_manager(
                    sec, "headers"
                )
        if t.error_tracker:
            sec = secretsmanager.Secret.from_secret_name_v2(
                self, "ErrorTracker", f"/{config.prefix}/observability/error-tracker"
            )
            self.environment["TSP_ERROR_TRACKER"] = "sentry"
            self.secrets["SENTRY_DSN"] = ecs.Secret.from_secrets_manager(sec, "dsn")
