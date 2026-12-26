"""Wire email into the app: the notifier, the hooks that send mail, and the background job registry."""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.accounts import Invite, Org, User
from tsp.cms import templates_dir as cms_templates_dir
from tsp.compliance import DataRequest
from tsp.crawl import safe_url
from tsp.engage import templates_dir as engage_templates_dir
from tsp.jobs import JobRegistry
from tsp.notify import FcmPush, Notifier, Outgoing, SesTransport, Templates, Webhooks
from tsp.notify import register_jobs as register_notify_jobs
from tsp.payments import BillingProfile, Invoice, Payment

from .ai import templates_dir as app_templates_dir

log = logging.getLogger("tsp_api.notify")


class LogTransport:
    """Development stand-in: prints what would be sent so signup and invite flows work without SES."""

    async def send(self, mail: Outgoing) -> str:
        log.info("email to=%s subject=%r category=%s", mail.to, mail.message.subject, mail.category)
        return "dev-" + mail.to


def build_notifier(env: Mapping[str, str] | None = None) -> Notifier:
    e = os.environ if env is None else env
    app_url = e.get("APP_URL", e.get("ADMIN_EXTERNAL_URL", "http://localhost:8000"))
    if e.get("SES_FROM") and not e.get("NOTIFY_SECRET"):
        # The development value is public: links signed with it could be forged for any address.
        raise ValueError("set NOTIFY_SECRET: SES_FROM sends real mail with signed links")
    transport = (
        SesTransport(
            e.get("AWS_REGION"),
            e.get("SES_CONFIG_SET_TRANSACTIONAL"),
            e.get("SES_CONFIG_SET_MARKETING"),
        )
        if e.get("SES_FROM")
        else LogTransport()
    )
    return Notifier(
        transport,
        Templates(app_templates_dir(), cms_templates_dir(), engage_templates_dir()),
        sender=e.get("SES_FROM", "dev <no-reply@localhost>"),
        brand=e.get("BRAND_NAME", "Your product"),
        base_url=app_url,
        secret=e.get("NOTIFY_SECRET") or "dev-only-notify-secret-change-me-0123456789",
        footer=e.get("EMAIL_FOOTER", ""),
    )


def build_push(env: Mapping[str, str] | None = None) -> FcmPush | None:
    """Push through Firebase Cloud Messaging when a service account is configured: its JSON in
    ``FCM_SERVICE_ACCOUNT``, or a path to it in ``FCM_SERVICE_ACCOUNT_FILE``. None otherwise."""
    e = os.environ if env is None else env
    raw = e.get("FCM_SERVICE_ACCOUNT")
    if not raw and e.get("FCM_SERVICE_ACCOUNT_FILE"):
        with open(e["FCM_SERVICE_ACCOUNT_FILE"], encoding="utf-8") as f:
            raw = f.read()
    if not raw:
        return None
    account = json.loads(raw)
    missing = [k for k in ("project_id", "client_email", "private_key") if not account.get(k)]
    if missing:
        raise ValueError(f"the FCM service account is missing {', '.join(missing)}")
    return FcmPush(account)


class Hooks:
    """Email sent when things happen. Each hook runs in a savepoint and can never break the action itself."""

    def __init__(self, notifier: Notifier, app_url: str, webhooks: Webhooks | None = None):
        self.n, self.app_url, self.webhooks = notifier, app_url.rstrip("/"), webhooks

    async def user_created(self, s: AsyncSession, user: User) -> None:
        if user.email:
            await self.n.queue(
                s, user.email, "welcome", {"name": user.name, "cta_url": self.app_url}
            )

    async def invite(self, s: AsyncSession, inv: Invite, token: str, org: Org) -> None:
        inviter = await s.get(User, inv.invited_by)
        await self.n.queue(
            s,
            inv.email,
            "invite",
            {
                "inviter": (inviter.name or inviter.email)
                if inviter and (inviter.name or inviter.email)
                else "A teammate",
                "org": org.name,
                "accept_url": f"{self.app_url}/app/invite?token={token}",
                "days": 7,
            },
        )

    async def receipt(self, s: AsyncSession, pay: Payment, inv: Invoice) -> None:
        to = (inv.buyer or {}).get("email")
        if to:
            await self.n.queue(
                s,
                to,
                "receipt",
                {
                    "invoice_number": inv.number,
                    "amount": f"{inv.currency} {Decimal(inv.total) / 100:,.2f}",
                    "description": inv.description,
                    "invoice_url": None,
                },
            )
        if self.webhooks is not None:
            await self.webhooks.emit(s, inv.org_id, "invoice.paid", invoice_paid(pay, inv))

    async def payment_failed(self, s: AsyncSession, pay: Payment) -> None:
        profile = await s.get(BillingProfile, pay.org_id)
        if profile:
            await self.n.queue(
                s,
                profile.email,
                "payment_failed",
                {
                    "description": pay.plan_code or "your plan",
                    "billing_url": f"{self.app_url}/app/orgs/{pay.org_id}/billing",
                },
            )
        if self.webhooks is not None:
            await self.webhooks.emit(s, pay.org_id, "payment.failed", payment_failed(pay))

    async def deletion_requested(self, s: AsyncSession, sub: str, req: DataRequest) -> None:
        user = await s.get(User, sub)
        if user and user.email and req.scheduled_for:
            await self.n.queue(
                s,
                user.email,
                "deletion_scheduled",
                {"date": req.scheduled_for.strftime("%d %B %Y")},
            )


def build_registry(
    notifier: Notifier,
    *,
    compliance: Any,
    payments: Any | None,
    env: Mapping[str, str] | None = None,
) -> JobRegistry:
    e = os.environ if env is None else env
    reg = JobRegistry()
    register_notify_jobs(
        reg,
        notifier,
        ses_queue_url=e.get("SES_EVENTS_QUEUE_URL") or None,
        region=e.get("AWS_REGION"),
    )

    @reg.job("compliance.run_due_deletions")
    async def purge(ctx: Any, payload: dict[str, Any]) -> None:
        n = await compliance.run_due_deletions(ctx.session)
        if n:
            log.info("completed %s account deletions", n)

    reg.schedule("compliance-deletions", "every 1h", "compliance.run_due_deletions")

    # Audit evidence: each month's snapshots and, once a month is over, what happened in it.
    @reg.job("compliance.collect_evidence")
    async def evidence(ctx: Any, payload: dict[str, Any]) -> None:
        await compliance.run_evidence_job(ctx.session)

    reg.schedule("compliance-evidence", "daily 01:30", "compliance.collect_evidence")

    if payments is not None:

        @reg.job("payments.issue_missing_invoices")
        async def invoices(ctx: Any, payload: dict[str, Any]) -> None:
            await payments.issue_missing_invoices(ctx.session)

        reg.schedule("payments-invoices", "every 15m", "payments.issue_missing_invoices")

    einvoicing = payments.einvoicing if payments is not None else None
    if einvoicing is not None:

        @reg.job("payments.register_einvoices")
        async def register_einvoices(ctx: Any, payload: dict[str, Any]) -> None:
            await einvoicing.register_pending(ctx.session)

        reg.schedule("payments-einvoices", "every 5m", "payments.register_einvoices")

    @reg.job("housekeeping")
    async def housekeeping(ctx: Any, payload: dict[str, Any]) -> None:
        """Retention (docs/legal/data-retention.md): finished jobs 14 days, webhook payloads 90 days, outbox 13 months."""
        s = ctx.session
        await s.execute(
            text(
                "DELETE FROM jobs WHERE status IN ('done', 'dead') AND finished_at < now() - interval '14 days'"
            )
        )
        await s.execute(
            text("DELETE FROM webhook_events WHERE received_at < now() - interval '90 days'")
        )
        await s.execute(text("DELETE FROM emails WHERE created_at < now() - interval '400 days'"))
        await s.execute(text("DELETE FROM events WHERE ts < now() - interval '400 days'"))
        # A signup nobody confirmed within 30 days never became consent to mail them: delete it.
        await s.execute(
            text(
                "DELETE FROM leads WHERE confirmed_at IS NULL AND created_at < now() - interval '30 days'"
            )
        )

    reg.schedule("housekeeping", "daily 03:15", "housekeeping")
    return reg


# Events organizations can subscribe their webhook endpoints to (``webhook.test`` is always allowed).
# docs/modules/jobs-notify.md lists each payload.
WEBHOOK_EVENTS: tuple[str, ...] = (
    "invoice.paid",
    "payment.failed",
    "document.indexed",
    "document.failed",
    "credits.low",
    "credits.empty",
    "story.published",
    "story.updated",
    "story.unpublished",
)


def invoice_paid(pay: Payment, inv: Invoice) -> dict[str, Any]:
    """The ``invoice.paid`` payload. Amounts are in the currency's smallest unit (paise, cents)."""
    return {
        "invoice_id": inv.id,
        "number": inv.number,
        "total": inv.total,
        "currency": inv.currency,
        "payment_id": pay.id,
        "plan": pay.plan_code,
        "issued_at": inv.issued_at.isoformat() if inv.issued_at else None,
    }


def payment_failed(pay: Payment) -> dict[str, Any]:
    """The ``payment.failed`` payload."""
    return {
        "payment_id": pay.id,
        "amount": pay.amount,
        "currency": pay.currency,
        "plan": pay.plan_code,
        "reason": pay.failure_reason,
    }


def document_webhooks(webhooks: Webhooks) -> Any:
    """A ``VectorService.on_status`` hook: ``document.indexed`` or ``document.failed``."""

    async def hook(s: AsyncSession, doc: Any) -> None:
        if doc.status not in ("ready", "failed"):
            return
        await webhooks.emit(
            s,
            doc.org_id,
            "document.indexed" if doc.status == "ready" else "document.failed",
            {
                "document_id": doc.id,
                "collection_id": doc.collection_id,
                "title": doc.title,
                "error": doc.error,
            },
        )

    return hook


async def webhook_guard(url: str) -> Any:
    """Webhook URLs must be https on port 443 and resolve only to public addresses."""
    return await safe_url(url, allowed_ports=(443,))


WEBHOOK_OFF_KIND = "webhooks.disabled"


def webhook_disabled_notice(accounts: Any, notify: Any) -> Any:
    """A ``Webhooks.on_disabled`` hook: an in-app notice (kind ``webhooks.disabled``) to each owner
    and admin of the organization, linking to its Webhooks page in the web app. ``notify`` has the signature of ``tsp.notify.notify_user``."""

    async def hook(s: AsyncSession, ep: Any) -> None:
        title = "A webhook endpoint was turned off"
        body = (
            f"{ep.url} stopped getting events: {ep.disabled_reason}. Check the receiver, send it "
            "a test from the Webhooks page and turn it back on there."
        )
        for m, _user in await accounts.members(s, ep.org_id):
            if m.role in ("owner", "admin"):
                await notify(
                    s, m.user_sub, WEBHOOK_OFF_KIND, title, body, f"/app/orgs/{ep.org_id}/webhooks"
                )

    return hook


def build_webhooks() -> Webhooks:
    """Outbound webhooks for organizations (``tsp.notify.webhooks``), checked by ``safe_url``."""
    return Webhooks(webhook_guard, events=WEBHOOK_EVENTS)
