# `tsp.jobs` and `tsp.notify`

Background work on Postgres (`tsp.jobs`, `python/packages/jobs`) and the email, push, SMS and in-app messages sent from it (`tsp.notify`, `python/packages/notify`).

## `tsp.jobs` — background work on Postgres
No queue service to run or pay for: jobs are rows.

```python
registry = JobRegistry()

@registry.job("send_report")
async def send_report(ctx, payload):          # ctx.session commits only if this returns normally
    ...

registry.schedule("nightly-report", "daily 02:30", "send_report", {"kind": "usage"})   # UTC

await enqueue(session, "send_report", {"org": org_id}, unique_key=f"report:{org_id}:2026-10")
```
- **Handler context.** `ctx.session` is the job's own transaction; `ctx.database` is the worker's `Database`, for a handler that opens sessions of its own (the SES bounce poller commits one per event).
- **Transactional enqueue.** `enqueue` writes in *your* transaction: if the request rolls back, the job never existed; if it commits, the job is guaranteed to run. This is the outbox pattern for free.
- **At-least-once.** Workers claim jobs with `FOR UPDATE SKIP LOCKED`, so any number can run side by side and each job runs on exactly one at a time (the test runs 4 workers over 40 jobs: every job once). A running job's lease (10 minutes) is renewed every third of it while the handler works, so a long job is never taken by a second worker; a worker that dies stops renewing, and the job is taken again once the lease runs out (if that was its last attempt it is marked `dead` instead, so a job that crashes its worker does not loop). Only the worker holding the lease can mark a job done or failed (`finish_job` and `fail_job` take `worker_id`). Write handlers to survive a repeat (use `unique_key`, idempotency refs). A `unique_key` stays taken after its job finishes; for work that can rightly be asked for again, call `release_key(session, key)` before `enqueue`, which frees the key of a job that is done or dead and keeps that of one still queued or running.
- **Retries.** Failures re-queue with exponential backoff (10 s doubling, capped at an hour, jittered) up to `max_attempts` (default 5), then the job is `dead` and keeps its error for you to read in the database. A worker claims only jobs its registry has a handler for and leaves the rest queued, so workers with different registries can share a database (upgrade every worker first: older ones claimed every job and marked one they had no handler for `dead`).
- **Schedules** (`every 15m`, `every 2h`, `daily 02:30`, `daily 09:00 @Asia/Kolkata`, `cron 30 2 * * mon-fri @America/New_York`) are rows in `cron_jobs`; due schedules become jobs with a unique key per tick, so two workers racing create one. A worker runs only the schedules its registry names, so removing one from the code stops it (its row stays in the table, unused).
- **Cron expressions and time zones.** `cron` takes five fields (minute, hour, day of month, month, day of week) with `*`, lists, ranges, `/step` and month and weekday names; when both day fields are restricted either may match, as in Vixie cron. Without `@Zone` a schedule is in UTC. A zone follows its wall clock through daylight saving: a time that does not exist on a clock-change day is skipped that day, and one that happens twice runs once. `every` schedules take no zone.
- **Missed runs.** If no worker ran at the due time, the default (`missed="run_once"`) runs the schedule once as soon as a worker is back, however late, and then carries on from now. `registry.schedule(..., missed="skip", grace=timedelta(minutes=5))` instead drops a run that is more than `grace` late, for work that only matters on time, such as a morning digest. The policy lives in the code, not the table.
- **Schedules** (`every 15m`, `every 2h`, `daily 02:30`) are rows in `cron_jobs`; due schedules become jobs with a unique key per tick, so two workers racing create one. A worker runs only the schedules its registry names, so removing one from the code stops it (its row stays in the table, unused).
- **Dead-letter queue.** A job that used up its attempts, or whose handler is not registered, is `dead`. `tsp.jobs.build_admin_router(staff, session)` gives staff `GET /jobs/dead` (filter by `name`, `queue`; page with `before_id`), `GET /jobs/dead/summary` (counts per job name and queue), `POST /jobs/dead/retry` (by `ids`, or `name` and/or `queue`; the job gets a fresh set of attempts) and `DELETE /jobs/dead?older_than_days=` (optionally by `name` or `queue`; purging frees the unique keys). Retries and purges write audit rows (`jobs.dead_retried`, `jobs.dead_purged`), so migrate `tsp.audit` too. The same operations are plain functions (`list_dead`, `retry_dead`, `purge_dead`). Mount the router on the admin API only: `staff` must be a dependency that returns the signed-in staff member (an object with `sub`) or raises 403.
- **Priorities and queue limits.** `enqueue(..., priority=10)` (-100 to 100, default 0): among due jobs, higher runs first, then oldest. A worker can cap how many jobs of a queue run at once across all workers, `Worker(registry, db, queues=["email", "reports"], queue_limits={"reports": 2})` or `tsp-jobs worker --queue reports --queue-limit reports=2`; 0 pauses a queue. The cap counts jobs whose lease is still valid, is enforced under a database lock so workers claiming together cannot exceed it, and every worker of that queue should be started with the same limit. Queues are served in the order listed, so name the important one first. Needs migration `jobs_0004`.
- **Where it runs.** At stage 0 inside the API process (`create_app(background=[worker_lifespan(registry)])`, no spare memory for another container). For scale-out set `TSP_JOBS_INLINE=0` and run `tsp-jobs worker --registry tsp_api.notifications:...` as a second ECS service from the same image.
- **Queue metrics and when to split.** `QueueMetrics(cloudwatch).lifespan()` (`tsp.jobs.metrics`) sends, every minute and per queue, how long the oldest due job has waited (`QueueAgeSeconds`), how many are due and running, and how many died in the last 24 hours, to CloudWatch (`TSP/Jobs`, dimension `Queue`). It reads the `jobs` table from a background task, not from a job, so a backed-up queue cannot hold up its own metric. The sample API turns it on with `JOBS_METRICS=cloudwatch`; in the stack, `jobs.metrics=True` sets that, allows the namespace, and alarms when the default queue's oldest job has waited over `jobs.queue_alarm_minutes` (default 15) or a job dies. When the queue-age alarm keeps firing while jobs run inside the API, that is the trigger to split: look at the dashboard's job queue and host rows first (a few slow jobs or a busy host point elsewhere), then set `TSP_JOBS_INLINE=0` and run the worker as its own service.
- **Stopping.** On SIGTERM or SIGINT `tsp-jobs worker` stops claiming, gives running jobs `--grace` seconds (default 30, `TSP_JOBS_STOP_GRACE`) to finish, and hands any still running back to the queue at once without using up an attempt (`release_job`); the in-API worker does the same with 10 seconds when the app shuts down. Keep the ECS stop timeout above the grace period.

- **Tracing and errors.** With tracing on ([08 Observability](../aws/08-observability.md)), each attempt is a span linked to the request that enqueued the job (saved in `trace_context`), and a job's final failure goes to the error tracker. Retries are not reported. The standalone `tsp-jobs worker` reads the same `TSP_TRACING` and `TSP_ERROR_TRACKER` settings and names its spans' service `tsp-jobs`.

Jobs this repo ships (`python/apps/api/src/tsp_api/notifications.py`): send email, poll SES events, run due account deletions (hourly), issue missing invoices (every 15 min), housekeeping (daily: finished jobs after 14 days, webhook payloads after 90, email outbox after 400), and deliver and prune outbound webhooks.

## `tsp.notify` — email, push, SMS, in-app
### Email
- **Outbox.** `notifier.queue(session, to, "invite", ctx)` renders once (so a bad template fails now, not at 3 a.m.), stores the message and enqueues delivery in your transaction. Delivery is idempotent: a retried job never sends twice.
- **Templates.** Jinja, HTML plus an automatic plain-text part; values are HTML-escaped; a missing variable is an error. Ships: `welcome`, `invite`, `receipt`, `payment_failed`, `deletion_scheduled`, `marketing_update`, `lead_confirm`, `feedback`. Add your own in a directory passed to `Templates(...)`.
- **Partials and plain text.** Templates share pieces with Jinja imports and includes: `{% from "partials.html" import button, details, note %}` gives a button (a link in the text part: `Label (url)`), a label and value table (`Label: value` lines) and a small note; your own files in the `Templates(...)` directory can be included the same way, and they win over built-in ones of the same name. The plain-text part is made from the HTML (lists become `- ` lines, tables become lines). Where that reads badly, put a `<name>.txt` next to `<name>.html`: it is rendered with the same variables, strictly, and not HTML-escaped, and used instead. Subject and text of every built-in template are snapshot-tested (`UPDATE_SNAPSHOTS=1 pytest packages/notify/tests/test_templates.py` after an intended change).
- **Transactional vs marketing.** Marketing is **opt-in** (no preference row = no consent), uses its own SES configuration set, and carries `List-Unsubscribe` plus one-click `List-Unsubscribe-Post` headers and a footer link. The link opens a confirmation page (mail scanners follow links, so a GET must not unsubscribe anyone); the button, or a mail client's one-click POST, does. Unsubscribing never blocks receipts or security mail.
- **Suppression.** Permanent bounces and complaints are suppressed for all mail, forever (even after account deletion, deliberately). Transient bounces are left to SES.
- **Events.** SES publishes bounces and complaints to SNS → SQS; the `notify.poll_ses_events` job reads the queue every minute. There is no public webhook to protect. Unparseable messages stay on the queue and move to the dead-letter queue.
- **Sent from the app:** welcome on first sign-in, invitation with a one-time link, receipt with each invoice, payment-failed notice, and deletion-scheduled confirmation. Hooks are best effort in a savepoint: an email problem never fails the action that caused it.

### Push, SMS, in-app
- **Push:** FCM HTTP v1 (`FcmPush`) from a service-account JSON; one OAuth token is reused, dead tokens are returned for deletion. Device tokens: `PUT /me/devices`. `push_to_user(push)` gives a `send(session, user_sub, title, body, data)` that pushes to every device a user registered and forgets the tokens FCM rejects. The sample API builds `FcmPush` when `FCM_SERVICE_ACCOUNT` holds the service account's JSON (or `FCM_SERVICE_ACCOUNT_FILE` its path), closes it on shutdown, and then pushes decisions on readers' takes and low credit alerts to owners and admins; a person who registered no device gets nothing. Keep the JSON in a secret, never in the image.
- **SMS:** `SnsSms` via Amazon SNS. In India every transactional SMS needs a **DLT-registered sender id and content template**; registration takes days and the template ids go in as message attributes. Budget for per-message cost and prefer email, push or passkeys for sign-in codes.
- **In-app:** `notify_user(...)`, `GET /me/notifications` (`NotificationsOut`: the unread count and a page of `NotificationOut`), `POST /me/notifications/read` (`MarkedReadOut`). The web app shows them behind a Notifications button in its header, with the unread count and "Mark all as read". A notice's `url` that starts with `/app/` opens that web app page in place and an `https://` one opens normally; the sample API's AI credits and webhook-disabled notices link to the organization's billing and Webhooks pages. `GET` and `PUT /me/email-preferences` answer with `EmailPreferencesOut`. The generated API client carries these shapes.

### Notification preferences (`tsp.notify.prefs`)
A matrix of categories (security, billing, product news ...) by channels (`email`, `push`, `in_app`, `sms`). You declare the categories, each with the channels it is sent on, the channels that are on by default and the ones that can never be switched off (a security alert by email):
```python
prefs = Preferences([
    Category("security", "Security alerts", defaults=frozenset({"email", "push"}), required=frozenset({"email"})),
    Category("product", "Product news", defaults=frozenset({"in_app"}), channels=frozenset({"email", "in_app"})),
], secret=NOTIFY_SECRET)
if await prefs.allowed(session, user_sub, "product", "email"): ...   # ask before sending
app.include_router(build_preferences_router(prefs, account, db_session), prefix="/api")
```
Only a person's own choices are stored (`notification_preferences`, migration `notify_0005`); untouched cells follow the category defaults, so adding a category needs no migration. `GET/PUT /api/me/notification-preferences` serve the settings page (a change that touches a required channel, an unknown category or a channel the category never uses is refused, and nothing is applied). `prefs.unsubscribe_token(user, category, channel)` makes a signed link for one category and channel: `GET /api/notifications/unsubscribe?token=` shows a confirmation page and changes nothing (mail scanners follow links), `POST` switches that one cell off. Choices are included in a person's data export and removed when they are erased. This is separate from marketing consent for email (`email_preferences`), which stays opt-in.

### Quiet hours and push batching (`tsp.notify.quiet`)
A person can have quiet hours (local wall-clock times in their time zone, past midnight is fine) and a batching window in minutes. Send pushes through `Delivery(push_to_user(fcm))` instead of calling the push function directly:
```python
delivery = Delivery(push_to_user(fcm))
await delivery.set_settings(s, user, timezone="Asia/Kolkata", quiet_start=time(22), quiet_end=time(7), batch_minutes=15)
await delivery.push(s, user, "Order shipped", "It is on its way")   # "sent", "held" or "batched"
register_push_flush(registry, delivery)                            # sends what is due, every minute
```
In quiet hours a push is held until they end; with a window, pushes within it go out together, and a person with several waiting gets one push ("3 new notifications" plus the first titles). `urgent=True` (security alerts) skips both. The in-app notification (`notify_user`) is never held: it is passive and is there when the app opens. Held pushes are not erased from the queue by changing settings; if quiet hours are set after a push was held, the flush still waits them out. Needs migration `notify_0006` (after `notify_0005`); settings and held pushes are removed when a person is erased.

### Outbound webhooks
`Webhooks` (`tsp.notify.webhooks`) sends an organization's own systems signed JSON when something happens in its account. Admins register https endpoints and the events each wants (`*` for all) at `GET`/`POST /orgs/{org_id}/webhooks`, remove one with `DELETE /orgs/{org_id}/webhooks/{id}`, rotate its secret with `POST .../{id}/rotate`, queue a `webhook.test` event with `POST .../{id}/test`, turn one off or back on with `POST .../{id}/disable` and `POST .../{id}/enable`, see deliveries, newest first, at `GET /orgs/{org_id}/webhook-deliveries` (filter with `endpoint_id`, `status` and `event`; page back by passing the last id as `before`) and send a failed one again with `POST /orgs/{org_id}/webhook-deliveries/{id}/resend`; `GET /orgs/{org_id}/webhooks/events` lists the events on offer. Adding, removing, rotating, turning off and on and resending are written to the audit log. The secret is returned once, when the endpoint is made or rotated.

- **Sending:** `await webhooks.emit(session, org_id, "invoice.paid", {...})` writes one delivery per subscribed endpoint in the caller's transaction (so nothing is sent for a change that rolls back) and queues `notify.webhook_deliver`. It leaves the caller's row-level security scope as it was. The body is `{"id", "type", "created_at", "org_id", "data"}`; headers carry `Webhook-Id` (the event id, the body's `id`, for de-duplicating), `Webhook-Event` and `Webhook-Signature: t=<unix time>,v1=<hex>`, an HMAC-SHA256 of `f"{t}.{body}"` with the endpoint's secret. For 24 hours after a rotation the old secret signs too, as a second `v1`. Receivers check with `tsp.notify.verify_signature(secret, header, body)` in Python, or `verifyWebhookSignature` and `readWebhookEvent` from `@tsp/api-client/webhooks` in JavaScript and TypeScript (Web Crypto only, so Node 20+, browsers and edge runtimes); both also refuse timestamps more than five minutes off. Check the raw body as received, before parsing it.
- **Retries:** any 2xx is delivered. Anything else, a timeout (10 seconds) or a refused address is retried after 1 minute, 5 minutes, 30 minutes, 2, 6, 12 and 24 hours, then the delivery is `failed`. `webhooks.resend(session, org_id, delivery_id)` queues a failed delivery again as a new delivery with the same body and event id, so a receiver that de-duplicates on `Webhook-Id` never handles an event twice; the failed one stays in the history. Redirects are not followed and at most 500 bytes of the answer are read. `notify.webhook_prune` deletes finished deliveries after 30 days.
- **Turning off:** after `disable_after` (default 5) deliveries to an endpoint have failed in a row, each after its full retry schedule, the endpoint is turned off: `emit` skips it, deliveries still queued for it end as `failed` ("the endpoint is turned off"), and the endpoint shows `disabled_at` and `disabled_reason`. Any delivered request resets the count. Test events are sent even to a turned-off endpoint and never count, so an admin can check it before turning it back on, which starts the count again. `on_disabled(session, endpoint)` runs in a savepoint when this happens; the sample API uses it to tell the organization's owners and admins in the app (`webhooks.disabled` notice).
- **Addresses:** every URL goes through a `guard` the app passes in, at registration and before each attempt, and the request connects to the address the guard checked, so a name cannot be re-pointed at a private address in between. The sample API uses `tsp.crawl.safe_url` with port 443 only, which refuses loopback, private, link-local and metadata addresses.
- **Isolation:** both tables have row-level security; every `Webhooks` method scopes itself to the organization it is given, the delivery job takes the organization from its row, and pruning looks across organizations. The webhook tests run as an ordinary database role, so the policies bind there as in production.
- **Limits:** ten endpoints per organization (`max_endpoints`), and `events=` restricts the names endpoints may subscribe to. The sample API's list is `WEBHOOK_EVENTS` in `tsp_api/notifications.py`.

The sample API sends these events (`WEBHOOK_EVENTS` in `tsp_api/notifications.py`). Each is queued in the transaction of the change, inside a savepoint, so a webhook problem never undoes the payment, the document, the AI call or the publish. Amounts are in the currency's smallest unit (paise, cents).

| Event | When | `data` |
|---|---|---|
| `invoice.paid` | a captured payment's invoice is issued | `invoice_id`, `number`, `total`, `currency`, `payment_id`, `plan`, `issued_at` |
| `payment.failed` | the gateway reports a failed payment | `payment_id`, `amount`, `currency`, `plan`, `reason` |
| `document.indexed` | a vector document is ready to search | `document_id`, `collection_id`, `title`, `error` (null) |
| `document.failed` | a vector document could not be indexed | `document_id`, `collection_id`, `title`, `error` |
| `credits.low` | the AI credit balance falls below the alert mark | `balance` |
| `credits.empty` | the AI credit balance reaches zero | `balance` |
| `story.published` | a CMS item goes live, now or on schedule | `item_id`, `slug`, `type`, `lang` (primary), `url`, `title`, `summary`, `version` (its number), `topics`, `langs` (each published language with its `url`), `published_at`, `updated_at` (null), `correction` (null) |
| `story.updated` | a story that is already live is replaced by a corrected version | the same fields as `story.published`, with `correction` (the kind) and `updated_at` (when the new version was saved); `published_at` is the original date |
| `story.unpublished` | a CMS item is taken down | `item_id`, `slug`, `type`, `lang`, `url` (the reason stays internal) |

In the web app, owners and admins manage all of this on the Webhooks page of their organization (`/app/orgs/{id}/webhooks`): add, test, rotate, turn off and on and remove endpoints, filter deliveries by endpoint and status, page back through them and resend failed ones. A turned-off endpoint shows why.

To add your own, put the name in `WEBHOOK_EVENTS` and call `webhooks.emit` where it happens (the app keeps the `Webhooks` instance on `app.state.webhooks`).

### Setup
See [aws/15-email.md](../aws/15-email.md) (DNS records, SES production access, DMARC).

### Data protection
Notification data joins the export and erasure flows: erasing a user deletes their notifications and device tokens and replaces recipient addresses in the outbox with a hash and empties the stored context. Bounce and complaint records stay.

### Delivery log, replay and suppression list (`tsp.notify.deliverylog`)

Staff routes (`build_staff_router(notifier, staff, session)`, under `/staff/email`) and the functions behind them need no new table: they read the `emails` outbox and the `email_suppressions` list.

- `GET /staff/email/log?to=&status=&template=&offset=&limit=` lists messages newest first (recipient, template, category, status, error, provider id, times). The message context, which can hold personal data, is never returned.
- `POST /staff/email/{id}/replay` (`replay`) puts a `failed` message, or a `suppressed` one whose recipient is no longer suppressed, back to `queued` with a fresh delivery job. A `sent` or `queued` message is refused with 409, so nothing is sent twice. Marketing replays also need the recipient's consent. `replay_failed(session, notifier, since=)` does this for every recent failure (after a provider outage) and counts the ones it had to refuse. Each replay writes an `email.replay` audit row.
- `GET /staff/email/suppressions?reason=&search=` lists suppressed addresses; `DELETE /staff/email/suppressions/{email}` removes one (audited as `email.suppression_removed`, with an optional note). A later bounce or complaint puts the address back.

