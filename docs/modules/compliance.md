# `tsp.audit` and `tsp.compliance`

The code side of the [legal templates](../legal/README.md): what the product must do, not just say.

## `tsp.audit` — append-only audit log
- `audit_log` table written with `record(session, "user.disabled", actor=Actor(sub, role), target=("user", id), request=request, reason="…")`. The row joins the caller's transaction, so it commits or rolls back with the change.
- A Postgres trigger rejects `UPDATE`, `DELETE` and `TRUNCATE`. (A database owner can still drop the trigger; give the application a separate, less privileged role as you grow.)
- Records the viewer IP (the `X-Forwarded-For` entry CloudFront appended, `TSP_TRUSTED_PROXY_HOPS` from the right; entries further left are whatever the client sent) and the request id that `tsp.server` puts on `request.state`.

## `tsp.compliance`
| Piece | What it does |
|---|---|
| `tsp-compliance render-legal` | fills `docs/legal/*.md` from `company.toml`, drops the template banner, rewrites cross-links to `/legal/<id>`, and writes `documents.json` (id, title, version, sha256, URL, whether consent is required). Fails on an undefined placeholder; `--strict` also fails while `(verify)` or optional markers remain. |
| Versions | default to the first 12 hex digits of the rendered text's checksum, so any edit asks users to accept again. Pin one in the config's `[versions]` table to keep it through editorial fixes. |
| Consent | `consents` rows (user, document, version, time, IP, user agent). `require_consent("terms","privacy")` returns `403 consent_required` with the stale documents; `POST /me/consents` records acceptance and rejects out-of-date versions with 409. |
| Export | `POST /me/export` runs every registered exporter, writes one JSON file to the private exports bucket (7-day expiry) and returns a presigned link. |
| Deletion | `POST /me/delete` starts a 30-day grace period: sessions end, the account is blocked (`account_pending_deletion`), `POST /me/delete/cancel` undoes it. After the grace period `run_due_deletions` runs every registered eraser, then deletes the Cognito user. Consent and request records are kept but detached from the person. If an eraser or Cognito fails, the database changes of that request are rolled back, it is marked `failed`, the account stays blocked and the next run tries again, so erasers must cope with running twice for anything they do outside the database. |
| Public config | `GET /legal/documents`, `GET /legal/config` (documents plus cookie categories) for the website and consent banner. |

Every route declares its response model (`LegalDocumentsOut`, `LegalConfigOut`, `ConsentStatusOut`, `ConsentsAcceptedOut`, `DataExportOut`, `AccountDeletionOut`, `AccountDeletionStatusOut`, `DeletionCancelledOut`), so the generated API client knows the shapes.

Other modules plug in without being imported: `compliance.register_exporter("notes", fn)` and `register_eraser`. Records the law requires you to keep (tax invoices) must be anonymized by their eraser, not deleted. Erasers run in the order they're registered, except those registered with `last=True`: the accounts module clears the profile that way, so every other eraser can still look the person up by their email address.

## Audit evidence
For a SOC 2 or ISO 27001 audit, `tsp.compliance` keeps a dated record of what the running product can show about itself. It is a starting point for an auditor, not a certificate: policies, training, supplier reviews and physical security are still yours to document, and `tsp/compliance/controls.py` lists those as manual.

- **Controls** (`controls.py`): each names its SOC 2 criteria and ISO 27001:2022 Annex A ids, what the kit already does, which collectors evidence it and what a person still has to do. Edit the list to match your own scope.
- **Collectors**: a *snapshot* runs once a month (members and roles, API keys, SSO connections, the database's role, row-level security and append-only triggers). An *activity* collector runs once a month has ended (staff actions with their reasons, access changes, audit counts, data requests, consents, security and backup-drill workflow runs). Add your own with `compliance.register_evidence(name, fn, kind=SNAPSHOT or ACTIVITY)`; `fn(session, period)` returns JSON.
- **Schedule**: the sample API runs `compliance.collect_evidence` daily at 01:30 UTC and collects whatever is due. A collector that fails does not stop the others; the job then fails, is retried and runs only what is still missing.
- **Storage**: the `evidence` table (migration `compliance_0002`) rejects updates, deletes and truncation, and keeps the SHA-256 of each record. Records hold pseudonymous user ids, never names or email addresses, so erasing a person does not rewrite them. A database owner can still drop the trigger, as with the audit log.
- **Staff console → Audit evidence** (superadmins only): the status of each control for a month, *Collect now* (today's state, including the month so far) and a zip for the auditor with the control list, one JSON file per record and a manifest of checksums. Collections and downloads are written to the audit log.
- **CI results**: set `EVIDENCE_GITHUB_REPO=owner/name` (and `EVIDENCE_GITHUB_TOKEN` for a private repository) to include the runs of `security.yml` and `backup-drill.yml`. A drill that is skipped because no AWS account is connected shows as skipped.

A collection can only be made of the present. A month that passed before the job was running has no snapshot, so switch it on before the audit window starts.

## Data retention (`tsp.compliance.retention`)

The [retention schedule](../legal/data-retention.md) says how long each kind of data stays; this module deletes what is older. A `RetentionClass(name, table, column, days, where=)` is written in code, so table and column names never come from a request; `DEFAULT_CLASSES` covers the first-party events (400 days) and AI usage records (395 days), and your app adds classes for its own tables (finished jobs, webhook payloads, unconfirmed waitlist signups). `audit_log`, `evidence`, `consents` and `data_requests` are refused as classes: they are append-only or proof that you responded.

- `purge(session)` is a dry run by default and returns, per class, the cutoff and how many rows would go. `purge(session, dry_run=False)` deletes in batches of 5,000, so one run never holds a long lock, and records the run in `retention_policies` (migration `compliance_0003`, with `last_run_at` and `last_deleted`). A class whose table this deployment lacks is skipped.
- `set_policy(session, "analytics_events", days=200)` changes a class's days (a minimum of one), `days=None` restores the default and `enabled=False` switches its purge off. `policies(session)` lists every class with its effective days and last run.
- `register_jobs(registry, classes=..., every="0 3 * * *", dry_run=False)` adds the daily `compliance.purge_retention` job. In a new deployment start with `dry_run=True`, read the log, then turn deletion on.
- Rollback: downgrading `compliance_0003` drops `retention_policies` and touches no other data. Deleted rows are gone; backups age out as the schedule says.

## Wiring (see `python/apps/api`)
```python
compliance = Compliance(manifest, store=S3ExportStore(bucket), identity=CognitoIdentity(pool_id))
consent, active = make_guards(compliance, current_user, db_session)
app.include_router(build_router(compliance, current_user, db_session), prefix="/api")
app.include_router(gated, prefix="/api", dependencies=[Depends(active), Depends(consent("terms", "privacy"))])
```
Apply migrations of both modules with `tsp-db migrate --module tsp.audit --module tsp.compliance` (the API container does it on start through `TSP_MIGRATE_MODULES`). Each module keeps its migrations on its own Alembic branch.

## Operations
- `run_due_deletions` has no scheduler yet: until `tsp.jobs` lands, run it from the admin console or a one-off task. Deadlines come from the privacy policy (30 days).
- Raise `log_retention_days` to 180 for production ([observability](../aws/08-observability.md)).
- Audit rows hold the pseudonymous user id, not email or name. The [retention schedule](../legal/data-retention.md) says how long they stay.
