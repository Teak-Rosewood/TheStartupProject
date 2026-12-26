"""One list of every table any module creates, so each test starts from a clean database, and the
ordinary role the app connects as."""

from tsp.db import url_as


def app_db(owner_url: str) -> str:
    """The URL the API connects with in these tests: an ordinary role provisioned by ``upgrade``
    (``app_url=``) from the owner, as in production, so row-level security binds and a missing
    scope call or grant fails here instead of live."""
    return url_as(owner_url, "tsp_app_test", "app-test")


ALL_TABLES = (
    "leads, events, referral_codes, referrals, feedback, webhook_deliveries, webhook_endpoints, emails, email_suppressions, email_preferences, notification_preferences, notification_settings, held_pushes, device_tokens, "
    "notifications, jobs, cron_jobs, credit_ledger, credit_accounts, invoices, invoice_sequences, webhook_events, "
    "coupon_redemptions, coupons, transfers, refunds, payments, subscriptions, payment_customers, plans, billing_profiles, sso_domains, sso_connections, api_keys, invites, "


    "transfers, refunds, payments, subscriptions, payment_customers, plans, billing_profiles, org_setting_history, org_settings, sso_domains, sso_connections, api_keys, invites, "
    "memberships, orgs, users, consents, data_requests, evidence, audit_log, alembic_version, notes, flags, files, usage_records, ai_catalog, ai_batches, "
    "transfers, refunds, payments, subscriptions, payment_customers, plans, billing_profiles, sso_domains, sso_connections, api_keys, invites, "
    "memberships, orgs, users, consents, data_requests, evidence, audit_log, alembic_version, notes, flags, flag_exposures, flag_schedules, files, usage_records, ai_catalog, ai_batches, "
    "transfers, refunds, payments, subscriptions, payment_customers, plans, billing_profiles, sso_domains, sso_connections, api_keys, invites, "
    "memberships, orgs, users, consents, data_requests, evidence, audit_log, alembic_version, notes, flags, files, usage_records, usage_budgets, ai_catalog, ai_batches, "
    "transfers, refunds, payments, subscriptions, payment_customers, plans, billing_profiles, sso_domains, sso_connections, api_keys, invites, "
    "memberships, orgs, users, consents, retention_policies, data_requests, evidence, audit_log, alembic_version, notes, flags, files, usage_records, ai_catalog, ai_batches, "
    "vector_chunks, vector_documents, vector_collections, crawl_pages, crawl_sources, "
    "pw_policies, pw_reads, pw_gifts, pw_credits, pw_unlocks, pw_offers, "
    "cms_complaint_events, cms_complaints, cms_windows, cms_corrections, cms_reviews, "
    "cms_disclosure_templates, cms_check_results, cms_variants, cms_series_items, cms_series, cms_items, cms_versions, "
    "cms_disclosure_templates, cms_check_results, cms_tm, cms_variants, cms_items, cms_versions, "


    "pw_policies, pw_reads, pw_gifts, pw_credits, pw_unlocks, "
    "cms_link_checks, cms_complaint_events, cms_complaints, cms_windows, cms_corrections, cms_reviews, "


    "pw_policies, pw_reads, pw_gifts, pw_credits, pw_unlocks, "
    "cms_related_pins, cms_complaint_events, cms_complaints, cms_windows, cms_corrections, cms_reviews, "
    "cms_disclosure_templates, cms_check_results, cms_variants, cms_items, cms_versions, "
    "en_submissions, en_onboarding, en_badges, en_points, en_streaks, en_receipts, en_responses, en_polls, "
    "cms_disclosure_templates, cms_check_results, cms_variants, cms_items, cms_versions, "
    "en_submissions, en_onboarding, en_badges, en_points, en_streaks, en_receipts, en_poll_snapshots, en_responses, en_polls, "
    "cms_disclosure_templates, cms_check_results, cms_variants, cms_items, cms_versions, "
    "en_submissions, en_onboarding, en_badges, en_points, en_streaks, en_receipts, en_reactions, en_responses, en_polls, "
    "cms_disclosure_templates, cms_check_results, cms_variants, cms_items, cms_versions, "
    "en_replies, en_submissions, en_onboarding, en_badges, en_points, en_streaks, en_receipts, en_responses, en_polls, "
    "pl_eval_runs, pl_events, pl_steps, pl_prompt_active, pl_prompts, pl_runs, "
    "g_aliases, g_claims, g_documents, g_enrichments, g_entities, g_links, g_observations, g_series, g_stances, "
    "src_checks, src_cursors, src_items, src_runs, src_sources, tr_candidates, tr_signals, tr_topic_changes, tr_topics"
)
