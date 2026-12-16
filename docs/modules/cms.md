# Editorial backend (`tsp.cms`)

Content items with versions, language variants, a review workflow, pluggable publish checks, scheduled publishing and disclosure blocks. Examples use recipes and product guides; the package is not tied to one kind of content.

Install `tsp-cms`, add `tsp.cms` to `TSP_MIGRATE_MODULES` (it needs `tsp.audit` and `tsp.jobs`), and build `CmsService(session)` per request. Register the scheduler job with `register_jobs(job_registry)`.

## Items, versions, variants

An item (`type`, `slug` unique per organization, `primary_lang`) has numbered versions. A version is never edited: `save_version(org, item_id, lang, title=, body=, ...)` stores a new one and makes it the latest in that language. `body` is a list of blocks (`{"type": "paragraph", "text": ...}`; the shape is yours). A version records `author_kind` (`human`, `ai`, `mixed`), the `tsp.pipeline` run that produced it (`ai_run_id`) and a change note. `cms_variants` keeps the latest version per language and whether it is `draft`, `ready` (`mark_variant_ready`) or `published`. Saving a new version in a language makes that variant a draft again; publishing marks every variant published, and the `AllVariantsReady` check blocks it until the languages you list are ready. Only the primary language sets the item's current version. `diff(org, a, b, item_id=None)` compares titles, summaries and blocks.

## Workflow

`draft` -> `submit` -> `in_review` -> `approve` -> `approved` -> `publish`, or `schedule(at)` and let the job publish. `request_changes` returns an item to `draft`. Rules the service enforces:

- Saving a new version of an item that is in review, approved or scheduled sends it back to `draft`, so what is published is what a reviewer approved.
- A version cannot be approved by the person who wrote it (`allow_self_approval=True` turns this off for one-person teams).
- A published item keeps serving its published version while a newer draft is prepared; the newer draft goes through submit, approve and publish again. `get_published(org, slug, lang)` is what readers see.
- `unpublish` needs a reason and removes the item from `get_published`.
- Every transition writes an audit entry (`cms.item.submit`, `.approve`, `.publish`, `.unpublish`, `.publish_blocked`...).

## Publish checks

Publishing runs every check registered for the item's type (`"*"` applies to all) against the current version and stores each result in `cms_check_results`. A failed `blocking` check raises `PublishBlocked` (with the failed checks and their details) and leaves the item as it was; a failed non-blocking check is recorded as a warning in the audit entry. Built in and registered by `default_registry()`: `required_fields` (slug, title, body) and `disclosure_present` (content with `author_kind` other than `human` needs an `ai_assistance` disclosure block). `AllVariantsReady(["en", "hi"])` is available when an item type must ship in several languages at once. Add your own: a class with `name`, `blocking` and `async run(ctx, item, version) -> CheckResult`, then `registry.register("recipe", MyCheck())` and pass `CmsService(session, checks=registry)`.

## Disclosure blocks

Blocks of type `ai_assistance`, `methodology` or `conflict` in `version.disclosures`. `disclosure(org, type, lang)` returns a block with the organization's wording (`set_disclosure_template`), falling back from `hi-IN` to `hi` to `en` to built-in English text.

## Scheduling

`schedule(org, item_id, at, actor)` needs an approved item and a timezone-aware time. `unschedule(org, item_id, actor)` takes a scheduled item back to `approved`, dropping its time and any pending correction note, with a `cms.item.unschedule` audit entry. The `cms.publish_due` job runs every minute and publishes due items. An item that fails its checks at that moment goes back to `approved` with a `cms.item.publish_blocked` audit entry, so it is not retried every minute. Tests drive the clock with `CmsService(session, clock=...)`.

## Editor API

`build_router(principal, session)` serves `/cms/items` (list, create, read, versions, submit, approve, request-changes, schedule, unschedule, publish, unpublish). `GET /cms/items` lists the organization's items newest first with their current version's title and save time, `{items, total}`; repeat `state` to filter (`?state=in_review` is the review queue) and page with `limit` (1 to 200, default 50) and `offset`. `GET /cms/items/{id}/versions/{version_id}` returns one version with its full content. `GET /cms/items/{id}/diff?from_version=&to_version=` compares two versions of the item (`VersionDiff`): the title and summary when they changed, and each run of body blocks that differs as `replace`, `delete` or `insert` with the old and new blocks; unchanged blocks are left out, and a version of another item is a 404. Both need the editor or reviewer role and see only the caller's organization (`CmsService.list_items` and `version` scope the session, and row-level security backs that up). `principal` is your dependency returning `Principal(org_id, sub, roles)`. Role `editor` can create, edit and submit; role `reviewer` can approve, request changes, schedule, unschedule, publish and unpublish. A blocked publish returns 409 with the failed checks. `GET /cms/items/{id}` lists the item's language variants (`variants`, primary language first, each with its state and latest version), and `POST /cms/items/{id}/variants/{lang}/ready` (editor role) marks one ready, audited as `cms.item.variant_ready`; a language with no version is a 409. In the web app the story editor opens any language with `?lang=`, starts a new language from the primary text, and lists the languages with a button to mark a draft ready; the review screen lists them too.

## Corrections and updates log

Replacing a published version needs a `kind` (`correction`, `clarification` or `update`) and a `public_note`; `publish(..., kind=, public_note=, internal_note=)` refuses without them and leaves the old version live. A scheduled republish takes the same fields at `schedule` time and applies them when the job publishes. `add_note` adds a log entry without a new version (a clarification, or the outcome of a complaint). The internal note stays in the CMS.

`build_public_router(session, org, base_url=)` serves the log without sign-in, cached for five minutes: `GET /public/cms/corrections` (all items), `GET /public/cms/items/{slug}/corrections`, and the same as RSS at `…/corrections.rss`. `org` is a fixed organization id or a function of the request (for example the Host header). Only entries of published items appear.

## Published stories for readers

The same `build_public_router` serves published stories without sign-in. `GET /public/cms/stories` lists them newest first (`type` may repeat to filter, `limit` 1 to 50, default 20, and `offset`), each with its slug, title, summary, language, publication time and an estimated reading time (`reading_seconds`, 200 words a minute, at least 30 seconds). `GET /public/cms/stories/{slug}?lang=hi` returns one story: the published variant in `lang` when there is one, otherwise the primary language, with its body blocks, disclosures, `langs` (every published language) and `version_id`. Drafts, scheduled, unpublished and other organizations' items are a 404, and who saved a version never appears. Nothing here writes content.

Pass `access=` (a FastAPI dependency returning a `StoryCheck`) to gate the story route, for a paywall. The check gets a `ServedStory` (item id, organization, type, version, language, reading time) and returns a `StoryAccess` (`full`, `reason`, `remaining`, `wall`, `require_account`), or `None` to serve everything. When `full` is false only the first `preview_blocks` blocks (default 2) are sent and `preview` is true; the rest never leaves the server. With a check, story responses are `private, no-store`; without one, both routes are cached for a minute.

## Review cadence and freezing

Publishing sets `review_due_at` to `review_after_days` later (default 30; override per item type with `LifecycleConfig(by_type={"news": (7, 3)})`). The daily `cms.lifecycle` job opens a review for items that are due and calls your `notify_review_due(item, deadline)` hook once (wire it to `tsp.notify`; it is not wired in the sample app). If nobody decides within `auto_freeze_after_days` (default 7) the item is frozen: `lifecycle="frozen"`, `frozen_reason="auto"`, and a public update note ("This article is no longer updated as of 9 April 2026.", in the item's language if a translation is configured). The job is safe to run twice. `list_items(org, review_due=True)` (`GET /cms/items?review_due=true`) lists the published, unfrozen items whose review date has passed, the longest overdue first; the web app's Due for review page uses it.

Editors decide with `decide_review(org, item_id, "living" | "frozen", actor, reason)`: `living` starts a new cycle (living items freeze too if a later review goes undecided), `frozen` freezes at once. `unfreeze` (reason required) returns a frozen item to `living`. Corrections can still be published to a frozen item and do not restart reviews. Jobs that rewrite, translate or re-fetch published content should skip anything for which `is_refreshable(item)` is false.

The editor API gains `POST /cms/items/{id}/review`, `/unfreeze` and `/notes`, and `publish` and `schedule` accept the correction fields.

Rollback: migration `cms_0002` only adds the `cms_corrections` and `cms_reviews` tables; downgrading drops them (the log is lost, content is not).

## Complaints desk

`ComplaintsDesk(session, config=, mailer=, notify_staff=)` (`mailer` is a `tsp.notify` `Notifier`). A complaint moves `received → acknowledged → in_progress → resolved` or `rejected`, or `escalated`, and every step is an event (internal, never shown to the complainant) and an audit entry.

- **Intake:** `POST /public/cms/complaints` (name, email, category, message of 10–5000 characters, optional page slug). Rate limited per address through `tsp.cache`, a captcha hook (`tsp.growth.Captcha` fits), and a hidden honeypot field that silently drops bots. The reply is only the reference number (`C-2026-000123`). The reader gets a receipt email with it; staff get a notice.
- **Deadlines are configuration** (`ComplaintsConfig`): `ack_hours` for a person to acknowledge, up to three `Level(handler, resolve_days)` entries for who handles it at each level and how long they have, categories, and how long before a deadline staff are warned. The defaults (72 hours; 30, 15, 15 days; desk, editor-in-chief, ombudsman) are neutral placeholders: set the values your rules require.
- **Hourly job `cms.complaints_sla`:** warns staff once before a deadline, and escalates a missed one to the next level (new handler, new deadline). A complaint already at the last level is flagged as overdue and looked at again a week later. Closed complaints are ignored. Staff routes under `/cms/complaints` let editors and reviewers read, acknowledge, assign and note; only reviewers resolve, reject and escalate. They answer with `ComplaintOut` (the detail route with `ComplaintDetail`, which adds the message, the complainant and the history, and the report with `ComplaintReport`), so the generated API client types them.
- **Resolving with a correction:** `resolve(..., correction=("correction", "public note"))` adds an entry to the page's public log and links it (`correction_id`, and the log entry carries `complaint_id`). The public feed never shows the complaint, only the note.
- **Listing:** `GET /cms/complaints?status=&level=` filters by status (`open` means anything not yet resolved or rejected) and level (1 to 3); any other value is a 422.
- **Reports:** `GET /cms/complaints/report?month=2026-03` (counts by category and status, escalations, median hours to acknowledge and days to close) and `report.csv` (one row per complaint without names, emails or text, safe to share with an auditor).
- **In the web app:** a Complaints page (linked from Stories) lists open complaints by default, marks an overdue deadline, and opens each one with its message, history and the steps the person's role allows. Members see acknowledge, assign, start and notes; owners and admins also escalate, reject and resolve, optionally with a note for readers on the story. A report page shows a month's figures and downloads the CSV.
- **Personal data:** a complainant's records are exported with their account data (matched by email) and erased by removing name, email, message and the free-text notes about them. Category, dates, level and outcome stay, so statistics and regulator evidence survive. Anonymous complainants can be erased by email on request through the same eraser.

**Row-level security.** `cms_complaints` and `cms_complaint_events` have a Postgres policy (migration `cms_0004`): a transaction sees only the organization set with `tsp.db.scope_org(session, org_id)`, which the desk calls for you; the hourly deadline job and account erasure use `scope_all_orgs`. It binds only a database role that is not a superuser, so run the app as an ordinary role. The rest of the CMS has the same protection since `cms_0005`; see [Row-level security](#row-level-security) below.

## Row-level security
Every CMS table has a Postgres policy: the complaints desk since `cms_0004`, and items, versions, language variants, check results, reviews, the corrections log, disclosure wording and windows since `cms_0005`. Versions, variants and reviews follow their item, and check results their version. `CmsService` and `Windows` set the scope for you: every method that takes `org_id` scopes to it (moving between organizations in one transaction is safe, because pending changes are written first), and the `cms.publish_due`, `cms.lifecycle` and `cms.windows_sync` jobs see every organization. Code of your own that queries `cms_*` tables directly must call `tsp.db.scope_org` (or `scope_all_orgs` for maintenance) first, or it sees no rows. The whole CMS test suite runs as an ordinary role, so a missing scope call fails a test. Rollback: downgrading `cms_0005` drops its policies and touches no data.

## Restricted-mode windows

`Windows(session).create(org, name, starts_at, ends_at, region=None, rules={...})`, `active(org, at, region)`. Rules: `block_types` (item types that cannot publish while the window is open) and `require_check` (attestations the item must carry in `attrs["attested"]`). `WindowRules` is the publish check that applies them; register it with `registry.register("*", WindowRules())`. A window with a region applies to items whose `attrs["region"]` matches, a window without one to everything. The job `cms.windows_sync` (every minute, given `flags=`) sets a `tsp.flags` flag `cms.window.<name>` on while the window is open, so other modules can react without knowing about the CMS. The flag key does not include the organization: use distinct window names if several organizations share a database.

`all(org)` lists an organization's windows and `delete(org, name)` removes one; given `actor=`, `create` and `delete` write `cms.window.create` and `cms.window.delete` to the audit log, and `create` raises `WindowExists` for a name already in use. The editor API serves them: `GET /cms/windows` (editors and reviewers), `POST /cms/windows` (`name`, `starts_at` and `ends_at` with a timezone, optional `region`, `block_types`, `require_check`) and `DELETE /cms/windows/{name}` (reviewers). In the web app a Windows page (linked from Stories) lists them with whether each is running, and owners and admins start and remove them there.

## In the sample app

`apps/api` mounts the editor routes (`/api/cms/...`), the staff complaints routes, and registers the three CMS jobs, the review reminder, the complaint notices and the compliance hooks. Roles come from organization membership: owners and admins are editor and reviewer, members editors; with several organizations send `X-Org-Id`. Set `CMS_PUBLIC_ORG` to the publishing organization's id to turn on the public routes (`/api/public/cms/stories`, `/api/public/cms/corrections`, the RSS feeds and `/api/public/cms/complaints`). When the paywall is on (`PAYWALL_SECRET`), each story view goes through it as `POST /api/paywall/read` would: it counts against the reader's meter, sets the `pw_m` cookie, and a walled reader gets the preview. Subscribers get the whole story unmetered when payments are on (see [paywall](paywall.md)). A signed-in reader sent the whole story also gets an engage read receipt started for the story's id and published version (`access.receipt` true), so the reader site sends reading pings to `/api/engage/receipts/{id}/ping` with no extra call; a preview never starts one. Without the paywall the route is anonymous and cacheable, so starting receipts is left to the product. The paywall item id is the CMS item id. Other settings: `CMS_EDITOR_EMAILS` (comma separated; reminders and notices go there), `CMS_REVIEW_AFTER_DAYS`, `CMS_AUTO_FREEZE_AFTER_DAYS`, `CMS_COMPLAINT_ACK_HOURS`, `CMS_COMPLAINT_LEVELS` (`desk:30,chief:15,ombudsman:15`), `CMS_COMPLAINT_CATEGORIES`. The staff console shows read-only views of items, corrections, reviews, complaints, complaint events and windows (support and superadmin roles; there is no create or edit in the console).

Rollback: migration `cms_0003` only adds `cms_complaints`, `cms_complaint_events` and `cms_windows`; downgrading drops them, so export the complaints report first if you have live complaints.

## Not built yet

Captcha provider wiring beyond `tsp.growth.Captcha`, SMS or push notices for staff, and per-organization complaint settings (the sample app uses one set for all).
