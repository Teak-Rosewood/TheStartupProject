"""Email, push, SMS and in-app notifications."""

from pathlib import Path

from .api import build_preferences_router
from .compliance import register as register_with_compliance
from .deliverylog import (
    ReplayRefused,
    build_staff_router,
    delivery_log,
    list_suppressions,
    remove_suppression,
    replay,
    replay_failed,
)
from .events import poll_ses_events
from .inapp import (
    forget_tokens,
    mark_read,
    notify_user,
    push_to_user,
    register_device,
    unread_count,
    user_tokens,
)
from .mailer import (
    MARKETING,
    SEND_JOB,
    TRANSACTIONAL,
    EmailTransport,
    Notifier,
    Outgoing,
    SesTransport,
    TransportError,
    register_jobs,
)
from .models import (
    DeviceToken,
    Email,
    EmailPreference,
    HeldPush,
    Notification,
    NotificationPreference,
    NotificationSettings,
    Suppression,
    WebhookDelivery,
    WebhookEndpoint,
)
from .prefs import CHANNELS, Category, Preferences
from .push import FcmPush, PushResult
from .quiet import Delivery, quiet_ends, register_push_flush
from .sms import SnsSms
from .templating import Rendered, Templates
from .webhooks import (
    RETRY_AFTER,
    NoSuchDelivery,
    NoSuchEndpoint,
    WebhookError,
    Webhooks,
    verify_signature,
)
from .webhooks_api import build_webhooks_router

__all__ = [
    "Delivery",
    "HeldPush",
    "NotificationSettings",
    "quiet_ends",
    "register_push_flush",
    "CHANNELS",
    "Category",
    "NotificationPreference",
    "Preferences",
    "build_preferences_router",


    "build_staff_router",
    "delivery_log",
    "list_suppressions",
    "remove_suppression",
    "replay",
    "replay_failed",
    "MARKETING",
    "RETRY_AFTER",
    "SEND_JOB",
    "TRANSACTIONAL",
    "DeviceToken",
    "Email",
    "EmailPreference",
    "EmailTransport",
    "FcmPush",
    "NoSuchDelivery",
    "NoSuchEndpoint",
    "Notification",
    "Notifier",
    "ReplayRefused",
    "Outgoing",
    "PushResult",
    "Rendered",
    "SesTransport",
    "SnsSms",
    "Suppression",
    "Templates",
    "TransportError",
    "WebhookDelivery",
    "WebhookEndpoint",
    "WebhookError",
    "Webhooks",
    "build_webhooks_router",
    "forget_tokens",
    "register_jobs",
    "mark_read",
    "migrations_path",
    "notify_user",
    "push_to_user",
    "poll_ses_events",
    "register_device",
    "register_with_compliance",
    "unread_count",
    "user_tokens",
    "verify_signature",
]


def migrations_path() -> Path:
    """Alembic version folder; pass this module to ``tsp.db.upgrade(modules=["tsp.notify"])``."""
    return Path(__file__).parent / "migrations" / "versions"
