import os
from datetime import UTC, datetime

URL = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
TABLES = (
    "en_submissions, en_onboarding, en_badges, en_points, en_streaks, en_receipts, en_poll_snapshots, en_responses, en_polls, "
    "en_reactions, en_submissions, en_onboarding, en_badges, en_points, en_streaks, en_receipts, en_responses, en_polls, "
    "en_replies, en_submissions, en_onboarding, en_badges, en_points, en_streaks, en_receipts, en_responses, en_polls, "
    "pl_eval_runs, pl_events, pl_steps, pl_prompt_active, pl_prompts, pl_runs, "
    "cms_complaint_events, cms_complaints, cms_windows, cms_corrections, cms_reviews, cms_disclosure_templates, "
    "cms_check_results, cms_variants, cms_series_items, cms_series, cms_items, cms_versions, flags, jobs, cron_jobs, audit_log, alembic_version"
    "cms_check_results, cms_variants, cms_items, cms_versions, flags, flag_exposures, jobs, cron_jobs, audit_log, alembic_version"
    "cms_check_results, cms_variants, cms_items, cms_versions, flags, flag_exposures, flag_schedules, jobs, cron_jobs, audit_log, alembic_version"
    "cms_check_results, cms_tm, cms_variants, cms_items, cms_versions, flags, jobs, cron_jobs, audit_log, alembic_version"


    "cms_link_checks, cms_complaint_events, cms_complaints, cms_windows, cms_corrections, cms_reviews, cms_disclosure_templates, "


    "cms_related_pins, cms_complaint_events, cms_complaints, cms_windows, cms_corrections, cms_reviews, cms_disclosure_templates, "
    "cms_check_results, cms_variants, cms_items, cms_versions, flags, jobs, cron_jobs, audit_log, alembic_version"
)
ORG = "pub1"
APP_ROLE = "tsp_engage_app"  # an ordinary role, so row-level security binds


class Clock:
    def __init__(self, at=datetime(2026, 3, 4, 9, 0, tzinfo=UTC)):  # a Wednesday
        self.at = at

    def __call__(self):
        return self.at
