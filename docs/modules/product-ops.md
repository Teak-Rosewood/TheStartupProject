# Product operations: flags, uploads, usage metering, AI gateway

Four small modules that most products need once real customers arrive. All are wired into `python/apps/api` and migrate with the others (`TSP_MIGRATE_MODULES`).

## Feature flags and kill switches (`tsp.flags`)
- A flag has a master switch, a rollout percentage, allow and deny lists (users, orgs), and plan rules. Evaluation order: master switch, deny lists, allow lists, plan, rollout percentage. The percentage bucket is a stable hash of the flag key and the org (or user), so raising it only adds people.
- A flag named `kill:<name>` is a kill switch. Code guards risky features with `require_not_killed("<name>")`; switching it on makes the feature refuse requests within about 30 seconds (the per-process cache time).
- `GET /api/flags` returns the flags marked `client_visible`, evaluated for the caller.
- Staff change flags in the admin console. Superadmins can change any flag; support staff can only change `kill:*` switches. Every change is audited with a reason.

## File uploads (`tsp.storage`)
- The browser asks the API for a presigned S3 POST (`/api/orgs/{id}/files`). S3 itself enforces the size limit, content type and key prefix, so file bytes never pass through the API. The answer (`UploadTicket`) carries the file id and the post's `url` and `fields`; `complete` answers with `UploadDone` and the download route with a signed `url` (`DownloadLink`), all typed in the generated API client.
- Files live under a per-organization prefix with a per-organization quota (`UPLOAD_MAX_MB`, `UPLOAD_ORG_QUOTA_MB`). Pending and ready files count. A rejected upload stops counting at once, and the hourly `storage.sweep_abandoned` job (`tsp.storage.register_jobs`, wired into the sample API) marks uploads still pending an hour after they were requested (`UploadPolicy.abandon_after_seconds`, never shorter than the upload link) as `abandoned`, deletes any object that arrived, and frees their quota.
- Before a file becomes available, `complete` reads it and checks that its bytes are the declared type (`tsp.storage.content_matches`: PNG, JPEG, WebP, GIF and PDF signatures; `text/plain` and `text/csv` must be UTF-8 without NUL bytes). A file that is not rejected with 422 and its object deleted. S3 only checks the `Content-Type` header the client chose. Types without a check pass; `UploadPolicy(check_content=False)` turns it off.
- A scan hook checks each file before it becomes available. `ClamdScanner(store, host, port)` streams it to a ClamAV daemon (`clamd`, INSTREAM over TCP or a Unix socket, no extra dependency) and rejects it when ClamAV reports a finding; the sample API turns it on with `UPLOAD_CLAMD=host:port`. It fails closed: if clamd cannot be reached or answers with an error, `complete` answers 503 `scan_unavailable`, the file stays pending with its object in place, and the client can try again. Set clamd's `StreamMaxLength` to at least `UPLOAD_MAX_MB`. The kit does not deploy clamd: run it as a sidecar or a small service next to the API, and keep its signatures updated (`freshclam`). Use it before accepting files from untrusted users.
- Enable with `uploads=UploadsConfig(enabled=True)` in the environment config. The bucket is private, retained on stack deletion, and CORS allows only your app origin.
- Files are exported and erased with the user's other data (see [compliance](compliance.md)).
- `files` has a Postgres policy (migration `storage_0002`): a transaction sees only the organization set with `tsp.db.scope_org`. Each `Uploads` method scopes the session to the organization it is given (so the caller's later queries on other protected tables see that organization too); the export and erasure hooks look across organizations, because one user's uploads can sit with several. Rollback: downgrading `storage_0002` drops the policy and touches no data.

## Usage metering (`tsp.metering`)
- `usage_records` is an append-only log of metered events per organization. `Rates` converts tokens to credits (rounded up, with a minimum charge). `GET /api/orgs/{id}/usage` shows recent usage.
- `usage_records` has a Postgres policy (migration `metering_0002`): a transaction sees only the organization set with `tsp.db.scope_org`. `record_usage` writes each record under its own organization and then puts the caller's scope back (with `tsp.db.org_scope`), so any module can call it mid-transaction; `usage_count(session, org_id, kind, since)` counts records the same way, for caps such as the crawler's monthly pages. Rollback: downgrading `metering_0002` drops the policy and touches no data.
- Credits are charged against the payments credits ledger, so prepaid plans and usage billing share one balance.

## AI gateway (`apps/api`, `tsp_api/ai.py`)
- `POST /api/v1/chat/completions` and `GET /api/v1/models`, OpenAI-compatible, authenticated with a customer API key that has the `chat` scope. `POST /api/v1/embeddings` needs the `embed` scope, and `POST /api/v1/retrieve` (search a [vector collection](vector.md)) the `retrieve` scope; the sample API passes its vector service as `AiGateway(vector=...)`, and without one the route answers 404. The schema types the answers (`ChatCompletionResponse`, `EmbeddingList`, `RetrieveResponse`, `ModelList`), so the generated API client and OpenAPI-based SDKs see their fields; a streamed chat is documented as `text/event-stream`.
- Order of checks: kill switch `kill:ai`, key and scope, per-plan requests per minute (`ai_rpm` plan feature, default 20), credit balance, optional moderation hook, then the call. Successful calls are charged by token usage; provider errors are not charged. Streaming responses are charged once the stream ends, from the provider's reported usage when it sends one and from an estimate otherwise.
- Provider keys come from environment variables (`GROQ_KEY` and so on). In AWS they are injected from one Secrets Manager secret; see [AI gateway setup](../aws/16-ai-gateway.md).
- A daily job (04:10) re-probes models and stores the working list in the `ai_catalog` table, so a model that disappears stops being routed to. Set `AI_VERIFY_FREE_ONLY=0` to probe paid models too (this costs a few tokens each).

## Not covered
Content moderation providers, quota alerts to customers, and per-model pricing tables are hooks or follow-ups, not built.
