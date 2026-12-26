"""The product events the sample API sends to organization webhooks, and their payloads."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from tsp.notify import Webhooks
from tsp_api.ai import admin_notices
from tsp_api.notifications import (
    WEBHOOK_EVENTS,
    Hooks,
    build_webhooks,
    document_webhooks,
)


class FakeWebhooks:
    def __init__(self):
        self.sent: list[tuple[str, str, dict]] = []

    async def emit(self, s, org_id, event, data):
        assert event in WEBHOOK_EVENTS
        self.sent.append((org_id, event, data))
        return ["d1"]


class FakeNotifier:
    def __init__(self):
        self.queued: list[tuple[str, str]] = []
        self.contexts: list[dict] = []

    async def queue(self, s, to, template, ctx):
        self.queued.append((to, template))
        self.contexts.append(ctx)


PAY = SimpleNamespace(
    id="pay1", org_id="org1", amount=49900, currency="INR", plan_code="pro", failure_reason=None
)
INV = SimpleNamespace(
    id="inv1",
    org_id="org1",
    number="TSP/2026-27/0007",
    total=49900,
    currency="INR",
    description="Pro plan",
    buyer={"email": "billing@food.example"},
    issued_at=datetime(2026, 12, 16, 9, 30, tzinfo=UTC),
)


class FakeSession:
    async def get(self, model, key):
        return SimpleNamespace(email="billing@food.example")


def test_every_event_is_one_webhooks_accepts():
    hooks = build_webhooks()
    assert hooks.events == {*WEBHOOK_EVENTS, "webhook.test"}
    assert isinstance(hooks, Webhooks)
    asyncio.run(hooks.aclose())


def test_a_receipt_sends_invoice_paid_after_the_email():
    sent, notifier = FakeWebhooks(), FakeNotifier()
    asyncio.run(Hooks(notifier, "https://app.test", sent).receipt(None, PAY, INV))
    assert notifier.queued == [("billing@food.example", "receipt")]
    assert sent.sent == [
        (
            "org1",
            "invoice.paid",
            {
                "invoice_id": "inv1",
                "number": "TSP/2026-27/0007",
                "total": 49900,
                "currency": "INR",
                "payment_id": "pay1",
                "plan": "pro",
                "issued_at": "2026-12-16T09:30:00+00:00",
            },
        )
    ]


def test_a_failed_payment_sends_payment_failed():
    sent, notifier = FakeWebhooks(), FakeNotifier()
    failed = SimpleNamespace(**{**vars(PAY), "failure_reason": "card declined"})
    asyncio.run(Hooks(notifier, "https://app.test", sent).payment_failed(FakeSession(), failed))
    # the email links to the organization's billing page in the web app
    assert notifier.contexts[0]["billing_url"] == "https://app.test/app/orgs/org1/billing"
    assert sent.sent == [
        (
            "org1",
            "payment.failed",
            {
                "payment_id": "pay1",
                "amount": 49900,
                "currency": "INR",
                "plan": "pro",
                "reason": "card declined",
            },
        )
    ]


def test_without_webhooks_the_hooks_only_send_email():
    notifier = FakeNotifier()
    asyncio.run(Hooks(notifier, "https://app.test").receipt(None, PAY, INV))
    assert notifier.queued == [("billing@food.example", "receipt")]


@pytest.mark.parametrize(
    ("status", "error", "event"),
    [("ready", None, "document.indexed"), ("failed", "no text found", "document.failed")],
)
def test_documents_send_indexed_or_failed(status, error, event):
    sent = FakeWebhooks()
    doc = SimpleNamespace(
        id="doc1", org_id="org1", collection_id="col1", title="Menu", status=status, error=error
    )
    asyncio.run(document_webhooks(sent)(None, doc))
    assert sent.sent == [
        (
            "org1",
            event,
            {"document_id": "doc1", "collection_id": "col1", "title": "Menu", "error": error},
        )
    ]


def test_other_document_states_send_nothing():
    sent = FakeWebhooks()
    doc = SimpleNamespace(
        id="d", org_id="o", collection_id="c", title="", status="pending", error=None
    )
    asyncio.run(document_webhooks(sent)(None, doc))
    assert sent.sent == []


@pytest.mark.parametrize(("state", "event"), [("low", "credits.low"), ("empty", "credits.empty")])
def test_credit_alerts_send_the_balance(state, event):
    sent = FakeWebhooks()

    class NoMembers:
        async def members(self, s, org_id):
            return []

    hook = admin_notices(NoMembers(), None, webhooks=sent)
    asyncio.run(hook(None, "org1", 12 if state == "low" else 0, state))
    assert sent.sent == [("org1", event, {"balance": 12 if state == "low" else 0})]


def test_stories_send_published_updated_and_unpublished(monkeypatch):
    """The names come from tsp.cms.webhooks; its tests cover the payloads against a database."""
    from tsp_api.cms import Cms

    async def payload(session, item, event, info, *, base_url):
        return {"item_id": str(item.id), "base": base_url, "event": event}

    monkeypatch.setattr("tsp.cms.webhooks.story_payload", payload)
    monkeypatch.setenv("SITE_URL", "https://site.test")
    sent = FakeWebhooks()
    cms = Cms(SimpleNamespace(editors=[]), None, webhooks=sent)
    item = SimpleNamespace(id="7f1c", org_id="org1")
    asyncio.run(cms.on_change(None, item, "published", {"version": 1, "correction": None}))
    asyncio.run(cms.on_change(None, item, "published", {"version": 3, "correction": "update"}))
    asyncio.run(cms.on_change(None, item, "unpublished", {}))
    assert [(o, e) for o, e, _ in sent.sent] == [
        ("org1", "story.published"),
        ("org1", "story.updated"),
        ("org1", "story.unpublished"),
    ]
    assert sent.sent[0][2] == {"item_id": "7f1c", "base": "https://site.test", "event": "published"}
    asyncio.run(Cms(SimpleNamespace(editors=[]), None).on_change(None, item, "unpublished", {}))


def test_owners_and_admins_hear_when_an_endpoint_is_turned_off():
    from tsp_api.notifications import webhook_disabled_notice

    class Members:
        async def members(self, s, org_id):
            assert org_id == "org1"
            return [
                (SimpleNamespace(role=r, user_sub=sub), None)
                for r, sub in (("owner", "u1"), ("admin", "u2"), ("member", "u3"))
            ]

    sent = []

    async def notify(s, sub, kind, title, body, url):
        sent.append((sub, kind, body))
        assert url == "/app/orgs/org1/webhooks"

    ep = SimpleNamespace(
        org_id="org1",
        url="https://hooks.example.com/in",
        disabled_reason="5 deliveries in a row failed",
    )
    asyncio.run(webhook_disabled_notice(Members(), notify)(None, ep))
    assert [(sub, kind) for sub, kind, _ in sent] == [
        ("u1", "webhooks.disabled"),
        ("u2", "webhooks.disabled"),
    ]
    assert "5 deliveries in a row failed" in sent[0][2]
