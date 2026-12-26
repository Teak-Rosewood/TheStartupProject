# `tsp.payments` — payments for India first

Razorpay is the default gateway, Stripe the second (customers paying from abroad), behind one interface. Money is always **integer minor units** (paise, cents) plus a currency code.

## What it does
| Piece | Behavior |
|---|---|
| Plans | defined in `plans.toml`, synced into the database on every start; removing one deactivates it (existing subscribers keep it). Kinds: `subscription`, `one_time`, `credit_pack`. |
| Checkout | `POST /orgs/{id}/billing/checkout` (org admins) creates a gateway order or subscription and returns what the browser SDK needs (Razorpay Checkout options, or a Stripe URL). The web app opens Razorpay Checkout in the page and sends a Stripe buyer to Stripe's hosted page, which returns them to `/app/billing/success` or `/app/billing/cancelled` and from there to the organization's billing page (`STRIPE_SUCCESS_URL`, `STRIPE_CANCEL_URL`). Either way the plan changes when the verified webhook arrives. While a subscription is being billed, a second one is refused (409): the current plan is cancelled first. A subscription that stopped being paid (`halted`, `paused`, or `pending` past the 3 days) is ended at the gateway when a new one is started, so it cannot begin charging again beside it. If two checkouts left open are both paid, the older subscription is set to stop with its paid period; refunding the doubled first charge is for finance to decide. |
| Webhooks | `POST /api/webhooks/{provider}`: the signature is verified over the **raw body** (HMAC-SHA256; Stripe also rejects timestamps older than 5 minutes), every event is stored once by its provider event id, then applied by a state machine. An event that arrives late never replaces the gateway payment that settled an order, and a second payment of one order is written to the audit log as `billing.extra_payment` for you to refund. A failure returns 5xx so the gateway retries; a forged request returns 400 and leaves no trace. |
| Entitlements | `entitlements(org)` and the `require_feature("exports")` dependency (402 `upgrade_required`). Active subscriptions are entitled; a failed renewal keeps access for 3 days (`Payments(grace=)`, `PAYMENT_GRACE_DAYS` in the sample API; `Entitlements.grace_ends_at` and the billing overview's `grace_ends_at` say when it stops); a cancelled subscription keeps access until the paid period ends, except a halted one, whose period was never paid for. |
| Cancelling | `POST /orgs/{id}/billing/cancel` (org admins) sets the subscription to end when the paid period does (`at_cycle_end`, default true). `GET /orgs/{id}/billing` reports `cancel_at_period_end`, and the web app's billing page has a Cancel subscription button behind a confirm, then says the date the plan stays until. |
| Billing details | `GET` and `PUT /orgs/{id}/billing/profile` (org admins): the legal name, billing email, address, optional GSTIN and country printed on GST invoices, and the city and PIN code that e-invoices need. A GSTIN is checked and gives the state code; a bad one is a 400 with the reason. The web app's billing page has a form for them. |
| Coupons | `coupons.create(...)` defines a code (percent or fixed, optional plans, `max_uses`, expiry); a buyer sends `coupon` with a one-time or credit-pack checkout and the order is created at the discounted amount, so the amount check, the invoice and GST all use what was paid. A code reserves a use at checkout (held for an hour), counts as used when the payment is captured, and every step is audited. Subscriptions are refused (use the gateway's coupons: their price lives in its plan). |
| Credits | an append-only ledger and a balance that cannot go negative. Grants and spends take a `ref` (payment id, request id) so retries never double-apply; concurrent spends are serialized by a row lock. Credit packs grant credits on capture; a full refund claws back unspent credits. |
| Refunds | staff request them (reason required, audited); the local records change when the gateway's refund webhook arrives. |
| Row-level security | billing profiles, customers, subscriptions, payments, invoices and credits are visible only to the organization a transaction is scoped to. Webhooks, refunds, transfers, the invoice sweep and the finance export work across organizations; `entitlements`, the credit calls and invoice issuing scope themselves and give the caller back its own scope, so other modules can call them mid-request. |
| GST invoices | one invoice per captured payment, a credit note per refund, numbered `INV/2627/000001` (at most 16 characters, as GST requires), **gapless per financial year** (April–March, judged in IST): the number is allocated in the same transaction as the invoice, so a rollback never burns one. PDF via reportlab (no system libraries), stored in a retained, versioned bucket. CSV export for your accountant. |
| Marketplace | `transfer()` sends part of a captured payment to a seller's linked account (Razorpay Route). The licensed gateway holds the money. |

### Webhook safety rules the tests enforce
- Unknown signature, tampered body, wrong secret, stale Stripe timestamp → rejected.
- Redelivery of the same event, or a second event announcing the same payment (`payment.captured` and `subscription.charged`) → applied once.
- A captured amount different from the order → recorded as `amount_mismatch`, nothing granted, audit entry written.
- An event that cannot be attributed to an organization → error, so the gateway redelivers.
- A failed invoice (storage down) never loses the payment; `issue_missing_invoices()` repairs it (a job runs it in phase 5).

## GST rules encoded (agree them with your CA)
- Tax-inclusive prices. For 18%: ₹1,180.00 → taxable ₹1,000.00 + tax ₹180.00.
- **Intra-state** (buyer state = your state, or a consumer with no state recorded): CGST + SGST in equal halves; an odd paisa stays in the taxable value so the halves match.
- **Inter-state:** IGST. **Export** (buyer outside India): zero-rated when `lut = true` (you filed a Letter of Undertaking), otherwise IGST is charged.
- Seller and buyer GSTINs are validated (format, a known state code from `tsp.payments.gst.STATES`, and check character); a buyer GSTIN fixes the state of supply. Place of supply is tested for every pair of states.
- Not built: TDS/TCS, reverse charge, foreign-currency conversion to INR on export invoices.

## E-invoicing (IRN)
Off until you set it up. Businesses above a turnover threshold must report their business-to-business and export invoices to the government's Invoice Registration Portal (IRP) through a GST Suvidha Provider (GSP). Ask your CA whether it applies to you, from which date, and how many days you have to report a document **(verify the current threshold and time limit)**.

> Built against the NIC e-invoice schema (version 1.1) and tested with a stand-in portal only. It has **not** been run against any GSP. Providers differ in addresses, sign-in and envelope, so run your provider's sandbox first and expect to adjust `HttpGspProvider` in `tsp/payments/einvoice.py`.

| Piece | Behavior |
|---|---|
| Which documents | invoices and credit notes dated `EINVOICE_FROM` or later, where the buyer gave a GSTIN or is outside India. Sales to consumers are not reported. |
| When | a job (`payments.register_einvoices`, every 5 minutes) after the invoice is issued, so a slow or unavailable provider never holds up a payment. |
| What is stored | the IRN, acknowledgement number and date and the signed QR on the invoice; the PDF is redrawn with the QR and IRN; the CSV export has `irn` and `irn_status` columns. |
| Missing details | a buyer without a city or PIN code is not sent. The reason shows on the invoice in the staff console, and it goes once the organization saves them. |
| Failures | an unreachable provider is tried again on the next run; a document the portal refuses, once a day. |
| Cancelling | finance staff, within 24 hours: *Staff actions* → *cancel einvoice*, with the invoice number, the portal's reason code (1 duplicate, 2 data entry mistake, 3 order cancelled, 4 other) and your reason. The number cannot be reported again, and no credit note or replacement invoice is issued for you; agree those with your CA. |
| Not supported | documents in a foreign currency (the job records why), amendments, e-way bills. |

To turn it on: give the seller a city and PIN code (`SELLER_CITY`, `SELLER_PINCODE`), then set `EINVOICE_BASE_URL`, `EINVOICE_FROM` and `EINVOICE_HEADERS`, the JSON object of sign-in headers your provider gives you. On AWS see [aws/14-payments](../aws/14-payments.md#e-invoicing). The app refuses to start on a half-finished setup.

## Setting up Razorpay
1. Create the account, complete KYC (needs your published Terms, Privacy and Refund pages; see [legal](../legal/README.md)).
2. **Test mode first.** Create a plan under Subscriptions → Plans for each subscription and paste its id into `plans.toml` (`provider_plan_id`).
3. Settings → API keys: create test keys. Settings → Webhooks: add `https://<your-domain>/api/webhooks/razorpay` with a secret you generate and the events `payment.captured`, `payment.failed`, `subscription.activated`, `subscription.charged`, `subscription.pending`, `subscription.halted`, `subscription.cancelled`, `subscription.completed`, `subscription.paused`, `subscription.resumed`, `refund.processed`, `refund.failed` (and `transfer.processed`, `transfer.failed` for marketplaces).
4. Store the credentials ([aws/14-payments](../aws/14-payments.md)) and set `payments.razorpay = True`.
5. **Run the full test-mode checklist** before going live: a one-time purchase, a subscription purchase and its renewal, a failed payment, a refund, and a cancellation. Check after each that the webhook was processed (`webhook_events`), the entitlement changed, the invoice PDF is correct, and the audit log has the entries.
6. Repeat with live keys and a small real payment you refund.

> The request and event shapes follow Razorpay's and Stripe's public documentation and are covered by tests with recorded-shape payloads. They have **not** been exercised against the live sandbox; step 5 is how you close that gap.

## Setting up Stripe
1. Create the account and, for each subscription, a recurring price; paste its id into `plans.toml` (`provider_plan_id`).
2. Developers → Webhooks: add `https://<your-domain>/api/webhooks/stripe` with the events `checkout.session.completed`, `checkout.session.async_payment_succeeded`, `checkout.session.async_payment_failed`, `invoice.paid`, `invoice.payment_failed`, `invoice_payment.paid`, `customer.subscription.updated`, `customer.subscription.deleted`, `charge.refunded`. Both the invoice shape before API version `2025-03-31` and the one after it are read; on the newer one, `invoice_payment.paid` is what lets a subscription charge be refunded.
3. Store the credentials ([aws/14-payments](../aws/14-payments.md)) and run the same test-mode checklist as for Razorpay.

## Recurring payments in India
Card and UPI AutoPay mandates follow RBI e-mandate rules: the customer authenticates when the mandate is set up, a pre-debit notification is sent, and charges above the per-transaction limit (₹15,000 for most categories **(verify)**) need extra authentication each time. For high-value plans use invoices or annual prepayment. See [pricing and billing](../startup/05-pricing-and-billing.md).

## Marketplaces
Holding customers' money and paying sellers later is payment aggregation, which needs RBI authorization. The supported route is a gateway's marketplace product (Razorpay Route): sellers complete the gateway's KYC (`create_linked_account` passes Razorpay's documented body through untouched), buyers pay the platform's order, and `transfer()` splits it. GST on marketplaces has special rules (TCS for e-commerce operators). **Get a lawyer's and a CA's opinion before launching payouts.**

## Wiring
```python
payments = Payments({"razorpay": RazorpayProvider(key_id, key_secret, webhook_secret)},
                    default_provider="razorpay", invoicer=Invoicer(seller, S3InvoiceStore(bucket)))
app.include_router(payments_api.build_router(payments, accounts_api.account, accounts_api.org_member, db_session), prefix="/api")
```
`python/apps/api/src/tsp_api/billing.py` builds all of it from environment variables. Migrations: `tsp-db migrate --module tsp.payments`. `RAZORPAY_API_BASE` sends Razorpay calls to a stand-in instead (http only on localhost); the browser tests in [`js/packages/e2e`](../../js/packages/e2e/README.md) use it.

Every route declares its response model, so the generated client in `js/packages/api-client` types the plans, billing overview, checkout, invoices and their PDF link (`{url}`, a short-lived signed link, or `null` when there is no PDF yet). The billing profile is `null` until one is saved.

## Staff console
Finance and superadmin see payments, subscriptions, invoices, refunds and transfers; finance can request a refund and cancel an e-invoice (reason required) and download a financial year's invoice CSV; support sees payments and subscriptions only. Every action is audited ([accounts and admin](accounts-admin.md)).
