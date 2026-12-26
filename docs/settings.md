# Settings

Every environment variable that the sample API (`python/apps/api`), the sample worker (`python/apps/worker`) and `tsp.server` read, with its default. Unset means the feature is off or uses the default shown. The module pages say more about each feature; this page is the list to check a deployment against. `make docs-check` fails when the code reads a variable that is not listed here (`docs/check_settings.py`).

On AWS, the CDK app sets the variables tied to its own resources; give it the others through `app_env` and `app_secrets` ([compute](aws/02-compute.md#your-products-settings)).

Copy `.env.example` to `.env` for local work; real environment variables win over the file.

## Server and database

| Variable | Default | What it does |
|---|---|---|
| `TSP_ENV` | `dev` | Environment name (`dev`, `staging`, `prod`). |
| `TSP_HOST` | `0.0.0.0` | Address the sample API listens on when started with `tsp-api`. |
| `TSP_PORT` | `8000` | Port the sample API listens on. |
| `TSP_API_PREFIX` | `/api` | Path prefix of every API route. |
| `TSP_ORIGIN_VERIFY` | none | When set, every request except `/health` must carry `X-Origin-Verify` with this value (CloudFront sets it). |
| `TSP_TRUSTED_PROXY_HOPS` | `1` | How many proxies append to `X-Forwarded-For`; `0` ignores the header. |
| `TSP_MAX_BODY_BYTES` | `1048576` | Largest request body read; larger ones get 413. `0` turns the cap off. |
| `CORS_ORIGINS` | none | Comma separated origins allowed to call the API from a browser. |
| `DATABASE_URL` | none | The app's Postgres connection (an ordinary role in production, so row-level security binds). |
| `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD` | port `5432`, name `app` | Build `DATABASE_URL` from parts, as ECS injects them from Secrets Manager. See [SQL on AWS](aws/05-sql.md). |
| `MIGRATION_DATABASE_URL` | none | The schema owner's connection, used only for migrations. |
| `DB_MIGRATE_USER`, `DB_MIGRATE_PASSWORD` | none | The schema owner's login, combined with `DB_HOST`, `DB_PORT` and `DB_NAME`. |
| `TSP_MIGRATE_ON_START` | off | `1` runs migrations when the API starts. |
| `TSP_MIGRATIONS` | `./migrations` | The Alembic folder that migrate-on-start runs. |
| `TSP_MIGRATE_MODULES` | the sample's list | Comma separated modules whose migrations run. |
| `TSP_MIGRATE_EXTRA_MODULES` | none | Comma separated modules migrated as well as those above. The CDK app sets it when the sample worker is on. |
| `CACHE_URL` | none | Redis or Valkey for rate limits and caches; without it limits allow everything. |
| `DYNAMODB_TABLE`, `DYNAMODB_ENDPOINT` | none | DynamoDB table the app opens at start, and a local endpoint such as DynamoDB Local. |
| `AWS_REGION`, `AWS_DEFAULT_REGION` | none | Region for S3, SES, DynamoDB and CloudWatch clients. |
| `EXPORT_BUCKET` | `/tmp/tsp-exports` in `dev` | S3 bucket for personal data exports ([compliance](modules/compliance.md)); outside `dev` exports are off without it. |
| `TSP_LEGAL_MANIFEST` | `/app/legal/documents.json` | The rendered legal documents manifest (`make legal-render`). |
| `TSP_JOBS_INLINE` | `1` | `0` when you run `tsp-jobs worker` separately instead of inside the API. |
| `JOBS_METRICS` | off | `cloudwatch` sends each job queue's age, due, running and dead counts to CloudWatch (`TSP/Jobs`) every minute. |
| `EVIDENCE_GITHUB_REPO` | none | `owner/name`; each month's runs of `security.yml` and `backup-drill.yml` become [audit evidence](modules/compliance.md#audit-evidence). |
| `EVIDENCE_GITHUB_TOKEN` | none | Token that may read Actions, needed when that repository is private. |

## Sign-in and staff console

See [accounts and staff console](modules/accounts-admin.md) and [auth on AWS](aws/04-auth.md).

| Variable | Default | What it does |
|---|---|---|
| `AUTH_ISSUER` | none | Token issuer for user sign-in (the Cognito user pool URL). |
| `AUTH_CLIENT_IDS` | none | Comma separated app client ids whose tokens are accepted. |
| `COGNITO_USER_POOL_ID` | none | The user pool, so that deleting an account also removes its sign-in. |
| `TSP_SSO_FEDERATION` | off | `1` keeps organizations' single sign-on connections in the user pool (needs `COGNITO_USER_POOL_ID`, `AUTH_CLIENT_IDS` and the identity provider permissions). |
| `ADMIN_ISSUER`, `ADMIN_CLIENT_ID`, `ADMIN_CLIENT_SECRET`, `ADMIN_DOMAIN`, `ADMIN_EXTERNAL_URL` | none | The staff console's sign-in. The console is off unless all five are set. |
| `ADMIN_ALLOWED_CIDRS` | anywhere | Comma separated networks allowed to open the staff console. |
| `INVITES_PER_DAY` | `50` | Invites one organization may create in 24 hours; `0` for no cap. |
| `PAYMENT_GRACE_DAYS` | `3` | Days a subscription keeps its plan after a renewal fails, counted from the period end. |
| `ENFORCE_SEATS` | off | `1` to refuse invites and joins past the current plan's `seats` feature (402 `seat_limit`). |
| `CONTENT_ROUTES` | off | `1` to mount the trend candidates (`/api/orgs/{id}/trends`) and the read-only knowledge graph (`/api/graph`) in the API. Needs the `worker` extra and the worker's migrations (`tsp.sources`, `tsp.trends`, `tsp.graph`). |

## Email, push and notices

See [jobs and notifications](modules/jobs-notify.md).

| Variable | Default | What it does |
|---|---|---|
| `SES_FROM` | log only | Sender address; email goes through SES only when this is set. |
| `SES_CONFIG_SET_TRANSACTIONAL`, `SES_CONFIG_SET_MARKETING` | none | SES configuration sets for the two kinds of mail. |
| `SES_EVENTS_QUEUE_URL` | none | SQS queue of SES bounces and complaints, which feed the suppression list. |
| `BRAND_NAME` | `Your product` (API), `SITE_NAME` (worker) | Product name in email templates. |
| `EMAIL_FOOTER` | empty | Text under every email, such as a postal address. |
| `APP_URL` | `ADMIN_EXTERNAL_URL`, else `http://localhost:8000` | The site's address, base of links in email: invites go to `/app/invite`, billing to `/app/orgs/<org>/billing`, unsubscribe to `/api/email/unsubscribe`. |
| `NOTIFY_SECRET` | a development value | Signs unsubscribe, preference and waitlist confirmation links. Set a long random value in production; required when `SES_FROM` is set. |
| `FCM_SERVICE_ACCOUNT`, `FCM_SERVICE_ACCOUNT_FILE` | none | Firebase service account JSON (or its path); turns on push. |

## Payments and invoices

See [payments](modules/payments.md) and [payments on AWS](aws/14-payments.md).

| Variable | Default | What it does |
|---|---|---|
| `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET` | none | Razorpay; on when all three are set. |
| `RAZORPAY_API_BASE` | Razorpay's API | A stand-in API for browser tests (https, or http on localhost). |
| `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET` | none | Stripe; on when both are set. |
| `STRIPE_SUCCESS_URL`, `STRIPE_CANCEL_URL` | `APP_URL/app/billing/success`, `APP_URL/app/billing/cancelled` | Where Stripe Checkout returns the buyer: the web app's return pages, which open the organization's billing page. Full URLs. |
| `DEFAULT_PAYMENT_PROVIDER` | the first configured | `razorpay` or `stripe`, when both are configured. |
| `TSP_PLANS_FILE` | `plans.toml` | The plans and their features. |
| `SUBSCRIBER_PLANS` | any paid plan | Comma separated plan codes that make a reader a subscriber. |
| `SELLER_LEGAL_NAME`, `SELLER_GSTIN`, `SELLER_ADDRESS`, `SELLER_STATE_CODE`, `SELLER_SAC` | none | Your details on GST invoices; invoices are issued only when all five are set. |
| `SELLER_GST_RATE` | `18` | GST rate in percent. |
| `SELLER_LUT` | `1` | `1` when you export services under a Letter of Undertaking (no IGST on exports). |
| `SELLER_CITY`, `SELLER_PINCODE` | none | Your city and PIN code; needed for e-invoicing. |
| `EINVOICE_BASE_URL` | none | Your GST Suvidha Provider's API (https, or http on localhost). Set it to report invoices to the portal ([payments](modules/payments.md#e-invoicing-irn)). |
| `EINVOICE_FROM` | none | First invoice date to report, `YYYY-MM-DD`; required with `EINVOICE_BASE_URL`. Earlier invoices are never sent. |
| `EINVOICE_HEADERS` | `{}` | The provider's sign-in headers as a JSON object. A secret. |
| `INVOICE_BUCKET` | none | Private S3 bucket for invoice PDFs. |

## Uploads and vector search

See [product operations](modules/product-ops.md) and [vector search](modules/vector.md).

| Variable | Default | What it does |
|---|---|---|
| `UPLOAD_BUCKET` | local folder | S3 bucket for uploads; without it files go to `/tmp/tsp-uploads`. |
| `UPLOAD_MAX_MB` | `10` | Largest single upload. |
| `UPLOAD_ORG_QUOTA_MB` | `1024` | Storage per organization. |
| `UPLOAD_CLAMD` | none | `host:port` of ClamAV; every upload is scanned before it is available. |
| `VECTOR_BACKEND` | Postgres | `s3vectors` stores vectors in S3 Vectors. |
| `VECTOR_S3_BUCKET` | none | The S3 Vectors bucket. |
| `VECTOR_DIMS` | `1024` | Embedding size. |
| `VECTOR_EMBED_MODEL` | `text-embedding-3-small` | Embedding model. |
| `VECTOR_MAX_CHUNKS_PER_ORG` | no cap | Chunk limit for plans without a `vector_chunks` feature. |
| `VECTOR_HINGLISH_MODEL` | off | A chat model that writes Hindi typed in Latin letters (Hinglish) in Devanagari, so search also finds Hindi passages. Only queries with common Hindi words call it. |
| `VECTOR_METRICS` | off | `cloudwatch` sends search latency and the ingest queue to CloudWatch. |

## AI gateway and models

See [AI](modules/ai.md), [product operations](modules/product-ops.md) and [the AI gateway on AWS](aws/16-ai-gateway.md).

| Variable | Default | What it does |
|---|---|---|
| `<PLATFORM>_KEY` | none | One per model provider, such as `GROQ_KEY` or `OPENROUTER_KEY`. The gateway is on when any is set. |
| `TSP_AI_CATALOG` | none | A catalog written by `tsp-ai verify`; the app refuses to start if the file is missing. |
| `TSP_AI_EMBEDDING_MODELS` | none | `platform:model:dims` entries, comma separated, when there is no catalog. A model id may contain colons; a trailing number of 32 or more is read as the dimensions. |
| `AI_CREDITS_PER_1K_IN`, `AI_CREDITS_PER_1K_OUT` | `1`, `3` | Credits per 1,000 input and output tokens. |
| `AI_MIN_CREDITS_PER_REQUEST` | `1` | Smallest charge for a request. |
| `AI_MODEL_RATES`, `AI_MODEL_RATES_FILE` | none | Per-model rates as JSON (or a file holding it). |
| `AI_DEFAULT_RPM` | `20` | Requests per minute for plans without `ai_rpm`. |
| `AI_LOW_CREDITS_AT` | `100` | Balance that triggers a low-credit notice. |
| `AI_CREDIT_EMAILS` | off | `1` emails low-credit notices as well as showing them in the app. |
| `AI_VERIFY_FREE_ONLY` | `1` | `0` lets the catalog check probe paid models too. |
| `AI_PROVIDER_PRICES` | none | What your AI provider charges, as JSON `{"model-id": [in, out]}` in US dollars per million tokens. The staff console's Metrics page uses it to estimate cost per organization. |
| `AI_MODERATION_MODEL` | off | Model that screens each gateway request before it is sent on ([content screen](modules/product-ops.md#content-screen)). |
| `AI_MODERATION_RULES_FILE` | built in | A file of rules to judge against instead of `tsp.ai.DEFAULT_RULES`. |

## Content (CMS)

See [CMS](modules/cms.md).

| Variable | Default | What it does |
|---|---|---|
| `CMS_PUBLIC_ORG` | none | The publishing organization; turns on the public story, corrections and complaint routes. |
| `CMS_TIMEZONE` | `UTC` | IANA time zone whose months the public archive and the complaints report use, such as `Asia/Kolkata`. |
| `CMS_EDITOR_EMAILS` | none | Comma separated addresses for review reminders and complaint notices. |
| `CMS_REVIEW_AFTER_DAYS` | `30` | Days after publishing until an item is due for review. |
| `CMS_AUTO_FREEZE_AFTER_DAYS` | `7` | Days an undecided review waits before the item is frozen. |
| `CMS_COMPLAINT_ACK_HOURS` | from the module | Hours to acknowledge a complaint. |
| `CMS_COMPLAINT_LEVELS` | `desk:30,chief:15,ombudsman:15` | Escalation levels and their days. |
| `CMS_COMPLAINT_CATEGORIES` | from the module | Comma separated complaint categories. |
| `CMS_TRANSLATE_MODEL` | `auto` | Model for drafted translations. |
| `CMS_TRANSLATION_MEMORY` | `0` | `1` reuses segments that were already translated (per organization, glossary-clean ones only) instead of sending them to the model again. |
| `CMS_TEMPLATES_FILE` | none | A JSON file of story templates by type: the blocks a story starts with and the ones it must have before it is submitted for review. |
| `CMS_AUTO_TRANSLATE` | off | Comma separated languages the scheduled job drafts for items that lack them. |
| `CMS_CHECK_LINKS` | off | `1` checks the links of published stories daily and serves `GET /cms/links` ([link checker](modules/cms.md#link-checker)); needs `SITE_URL` to tell internal links from external ones. |
| `CMS_AUTO_TRANSLATE_LIMIT` | `10` | Items translated per run. |
| `PAYWALL_SECRET` | none | Signs paywall meters; turns on the [paywall](modules/paywall.md). |

## Reader engagement

See [reader engagement](modules/engage.md).

| Variable | Default | What it does |
|---|---|---|
| `ENGAGE_TIMEZONE` | `Asia/Kolkata` | Where reading weeks start on Monday. |
| `ENGAGE_WEEKLY_GOAL` | `1` | Items read per week to keep a streak. |
| `ENGAGE_ONBOARDING_STEPS` | `welcome,interests` | Comma separated steps a reader finishes before submitting takes. |
| `ENGAGE_REQUIRE_SUBSCRIPTION` | `1` | `0` lets any onboarded reader submit. |
| `ENGAGE_MODERATION_MODEL` | `claude-haiku-5-5` | Model for rubrics without one of their own. |
| `ENGAGE_PRICE_IN`, `ENGAGE_PRICE_OUT` | the moderation model's entry in `AI_PROVIDER_PRICES`, else `1.0`, `5.0` | USD per million tokens for the moderation budget. Set `AI_PROVIDER_PRICES` (it also prices the staff console's cost estimate) or these two. |
| `ENGAGE_THRESHOLDS` | the rubric's | `dimension=fail:flag` pairs, comma separated. |
| `ENGAGE_PROMPT_DIRS` | none | Comma separated folders of your own prompt files. |
| `ENGAGE_BLOCKLIST` | none | Comma separated words; a take that uses one (whole word, any case) is refused. |
| `ENGAGE_SUBMITS_PER_HOUR` | `10` | Takes one reader may submit per hour; `0` for no limit. |
| `ENGAGE_PINGS_PER_MINUTE` | `30` | Reading pings per reader per minute (the reader components ping every 15 seconds); `0` for no limit. |
| `ENGAGE_REACTIONS_PER_MINUTE` | `20` | Story reactions per reader per minute; `0` for no limit. |
| `ENGAGE_REPLY_DEPTH` | `0` | How deep replies to accepted takes may nest; `0` turns replies off (no routes are mounted). |
| `ENGAGE_EMAIL_NOTICES` | off | `1` emails moderation decisions as well. |

## Growth and crawling

See [growth](modules/growth.md), [crawl](modules/crawl.md) and [sources](modules/sources.md).

| Variable | Default | What it does |
|---|---|---|
| `CAPTCHA_PROVIDER` | `none` | Check waitlist sign-ups with `turnstile` or `hcaptcha`. |
| `CAPTCHA_SECRET` | empty | The provider's secret key. |
| `LEAD_CONSENT_TEXT` | a launch-updates sentence | Consent wording stored with each waitlist sign-up. |
| `FEEDBACK_EMAIL` | none | Shared inbox that gets each in-app feedback message, with the sender's address. Without it, feedback is only stored and shown in the staff console. |
| `CRAWL_USER_AGENT` | the crawler's own | User agent the crawler sends. |
| `CRAWL_RENDER` | off | `fargate` renders `render: always` sources in the separate render worker. |
| `CRAWL_RENDER_TOKEN` | none | Shared token between the API and the render worker. |
| `TSP_SOURCES_SECRET_<NAME>` | none | API keys for source connectors: `TSP_SOURCES_SECRET_RECIPES_API_KEY` becomes `recipes_api_key`. |

## Worker

See [the worker's README](../python/apps/worker/README.md).

| Variable | Default | What it does |
|---|---|---|
| `WORKER_ORG_ID` | `sample` | The organization whose topics, graph and published items the jobs use. |
| `SITE_URL`, `SITE_NAME` | `http://localhost:8000`, `Sample site` | The public site the generated files describe. |
| `SITE_LANGUAGES`, `SITE_DEFAULT_LANG` | `en,hi`, the first language | Languages of the generated site. The default language is the `x-default` alternate in the sitemaps. |
| `SITEMAP_PAGE_SIZE` | `50000` | URLs per generated sitemap file; a language with more is split into `sitemap-<lang>-2.xml` and so on. |
| `WORKER_SOURCES`, `WORKER_SOURCE_STREAM` | `recipes-sample`, `recipes` | Sources that feed the graph and trends. |
| `SAMPLE_RECIPES_URL` | `https://recipes.example.com` | The invented site the sample connector reads. |
| `TRENDS_FEEDS` | none | Comma separated RSS or Atom feeds for trend signals. |
| `TRENDS_GDELT` | off | `1` adds the GDELT coverage signal. |
| `PAYWALLED_TYPES` | none | CMS item types marked as gated in structured data. |
| `TSP_WORKER_DIR` | `./worker-data` | Local folder for generated files. |
| `TSP_WORKER_BUCKET` | none | S3 bucket instead of the local folder. |
| `TSP_SOURCES_BUCKET` | none | S3 bucket for raw source files. |
| `DIGEST_WEEKDAY` | `0` (Monday) | Day the weekly newsletter goes out. |
| `I18N_DIRS` | none | Extra message catalog folders (`<dir>/<lang>/messages.po`). |

## Command-line tools and the render worker

Read by the library packages' own commands (`tsp-db`, `tsp-jobs`, `tsp-ai`, `tsp-sources`) and by the crawl render worker, not by the sample apps.

| Variable | Default | What it does |
|---|---|---|
| `TSP_APP_DATABASE_URL` | none | `tsp-db migrate --app-url`: the URL the app connects with, as its own role; the role is created or updated and granted the tables after migrating. |
| `TSP_JOBS_REGISTRY` | none | `tsp-jobs worker --registry`: `module:attribute` of the `JobRegistry` to run. |
| `TSP_JOBS_STOP_GRACE` | `30` | Seconds `tsp-jobs worker` lets running jobs finish after SIGTERM. |
| `TSP_AI_SERVER_KEY` | none | Bearer key for `tsp-ai serve`; required to listen on a non-loopback host unless `--insecure` is passed. |
| `TSP_SOURCES_DIR` | `./sources-data` | Where the `tsp-sources` command keeps raw fetched pages. |
| `TSP_SOURCES_CONNECTORS` | none | Comma separated modules the `tsp-sources` command imports to register their connectors. |
| `CRAWL_API_URL` | none | Render worker: base URL of the API it takes render jobs from (with `CRAWL_RENDER_TOKEN`). |
| `CRAWL_IDLE_EXIT_MINUTES` | `10` | Render worker: minutes without work before it exits. |
| `CRAWL_RENDER_CLUSTER` | none | With `CRAWL_RENDER=fargate`: ECS cluster the render worker task runs in. |
| `CRAWL_RENDER_TASK_DEFINITION` | none | With `CRAWL_RENDER=fargate`: task definition of the render worker. |
| `CRAWL_RENDER_SUBNETS` | none | With `CRAWL_RENDER=fargate`: comma separated subnets for the task. |
| `CRAWL_RENDER_SECURITY_GROUPS` | none | With `CRAWL_RENDER=fargate`: comma separated security groups for the task. |
| `CRAWL_RENDER_MAX_TASKS` | `1` | With `CRAWL_RENDER=fargate`: most render worker tasks running at once. |
| `TSP_TRACING` | `off` | `otlp` or `console` turns tracing on ([observability](aws/08-observability.md)). |
| `TSP_TRACE_SAMPLE_RATIO` | `1` | Share of new traces kept, 0 to 1. |
| `TSP_TRACE_AUTO` | `1` | `0` turns off the automatic spans for SQL statements and outgoing HTTP requests. |
| `OTEL_SERVICE_NAME` | none | Service name on spans. |
| `TSP_ERROR_TRACKER` | `off` | `sentry` sends unhandled errors to Sentry; needs `SENTRY_DSN`. |
| `SENTRY_DSN` | none | Sentry project address for `TSP_ERROR_TRACKER=sentry`. |

## Load test

Read by `python -m tsp_api.loadtest`, not by a running app. See the [scaling playbook](aws/10-scaling-playbook.md#load-test-before-each-stage).

| Variable | Default | What it does |
|---|---|---|
| `LOADTEST_TOKEN` | none | Bearer token sent with every request, for signed-in routes. `--token-env` names another variable. |
