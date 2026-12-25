"""Build the payments service from environment variables (credentials come from Secrets Manager)."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from tsp.payments import (
    EInvoicing,
    HttpGspProvider,
    Invoicer,
    LocalInvoiceStore,
    PaymentProvider,
    Payments,
    RazorpayProvider,
    S3InvoiceStore,
    Seller,
    StripeProvider,
    load_plans,
)


def stripe_return_base(env: Mapping[str, str]) -> str:
    """The web app's base URL (``APP_URL`` + ``/app``), where Stripe Checkout sends the buyer back."""
    site = env.get("APP_URL") or env.get("ADMIN_EXTERNAL_URL") or "http://localhost:8000"
    return f"{site.rstrip('/')}/app"


def build_payments(env: Mapping[str, str] | None = None, **hooks: Any) -> Payments | None:
    """None when no gateway is configured, so an app without payments still starts."""
    e = os.environ if env is None else env
    providers: dict[str, PaymentProvider] = {}
    if (
        e.get("RAZORPAY_KEY_ID")
        and e.get("RAZORPAY_KEY_SECRET")
        and e.get("RAZORPAY_WEBHOOK_SECRET")
    ):
        providers["razorpay"] = RazorpayProvider(
            e["RAZORPAY_KEY_ID"],
            e["RAZORPAY_KEY_SECRET"],
            e["RAZORPAY_WEBHOOK_SECRET"],
            base_url=_razorpay_base(e.get("RAZORPAY_API_BASE")),
        )
    if e.get("STRIPE_SECRET_KEY") and e.get("STRIPE_WEBHOOK_SECRET"):
        # Stripe needs full URLs; the defaults are the web app's return pages under APP_URL.
        app = stripe_return_base(e)
        providers["stripe"] = StripeProvider(
            e["STRIPE_SECRET_KEY"],
            e["STRIPE_WEBHOOK_SECRET"],
            success_url=e.get("STRIPE_SUCCESS_URL") or f"{app}/billing/success",
            cancel_url=e.get("STRIPE_CANCEL_URL") or f"{app}/billing/cancelled",
        )
    if not providers:
        return None

    invoicer = None
    if all(
        e.get(k)
        for k in (
            "SELLER_LEGAL_NAME",
            "SELLER_GSTIN",
            "SELLER_ADDRESS",
            "SELLER_STATE_CODE",
            "SELLER_SAC",
        )
    ):
        store = (
            S3InvoiceStore(e["INVOICE_BUCKET"], e.get("AWS_REGION"))
            if e.get("INVOICE_BUCKET")
            else LocalInvoiceStore("/tmp/tsp-invoices")
        )
        seller = Seller(
            e["SELLER_LEGAL_NAME"],
            e["SELLER_GSTIN"],
            e["SELLER_ADDRESS"],
            e["SELLER_STATE_CODE"],
            e["SELLER_SAC"],
            gst_rate=Decimal(e.get("SELLER_GST_RATE", "18")),
            lut=e.get("SELLER_LUT", "1") == "1",
            city=e.get("SELLER_CITY", ""),
            pincode=e.get("SELLER_PINCODE", ""),
        )
        invoicer = Invoicer(seller, store)
    einvoicing = build_einvoicing(e, invoicer)
    default = e.get("DEFAULT_PAYMENT_PROVIDER") or next(iter(providers))
    return Payments(
        providers,
        default_provider=default,
        invoicer=invoicer,
        einvoicing=einvoicing,
        free_features={"seats": 1},
        grace=timedelta(days=int(e.get("PAYMENT_GRACE_DAYS", "3"))),
    )


def build_einvoicing(e: Mapping[str, str], invoicer: Invoicer | None) -> EInvoicing | None:
    """GST e-invoicing is off until ``EINVOICE_BASE_URL`` is set. A half-finished setup stops the app
    at start, so invoices are never silently left unreported."""
    base_url = e.get("EINVOICE_BASE_URL")
    if not base_url:
        return None
    if invoicer is None:
        raise ValueError("EINVOICE_BASE_URL needs the SELLER_* settings")
    if not e.get("EINVOICE_FROM"):
        raise ValueError("EINVOICE_BASE_URL needs EINVOICE_FROM, the first invoice date to report")
    headers = json.loads(e.get("EINVOICE_HEADERS") or "{}")
    if not isinstance(headers, dict) or not all(isinstance(v, str) for v in headers.values()):
        raise ValueError("EINVOICE_HEADERS must be a JSON object of strings")
    return EInvoicing(
        invoicer,
        HttpGspProvider(base_url, headers),
        start=date.fromisoformat(e["EINVOICE_FROM"]),
    )


def _razorpay_base(value: str | None) -> str:
    """Razorpay's API, or a stand-in for browser tests (``RAZORPAY_API_BASE``).

    Plain http is only accepted on this machine, so a stray setting cannot send card payment
    requests over the network unencrypted.
    """
    if not value:
        return "https://api.razorpay.com/v1"
    url = urlsplit(value)
    local = url.hostname in ("localhost", "127.0.0.1", "::1")
    if url.scheme != "https" and not (url.scheme == "http" and local):
        raise ValueError("RAZORPAY_API_BASE must be https, or http on localhost")
    return value.rstrip("/")


def plans_path(env: Mapping[str, str] | None = None) -> Path | None:
    e = os.environ if env is None else env
    p = Path(e.get("TSP_PLANS_FILE", "plans.toml"))
    return p if p.exists() else None


async def sync_plans_on_start(payments: Payments, database_url: str, path: Path) -> int:
    from tsp.db import Database

    plans = load_plans(path)
    db = Database(database_url)
    try:
        async with db.session() as s:
            await payments.sync_plans(s, plans)
    finally:
        await db.dispose()
    return len(plans)
