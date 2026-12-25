# Start a new product on the kit

Two ways in. Prefer the first: upgrades stay a version bump.

## A: your product depends on a release
Your repository holds only your product, and takes the kit at a tag.

1. **Python**: add the modules you use with `[tool.uv.sources]` entries pointing at one release tag ([getting started](../getting-started.md#pin-a-released-version-from-git)).
2. **JavaScript** (from 0.4.0): install `api-client` and `reader` from the release files ([js/README](../../js/README.md#using-api-client-and-reader-in-a-product)).
3. **Compose your API** the way `python/apps/api/src/tsp_api/main.py` does: mount the routers you need, register their jobs, and register their data with `tsp.compliance` so account export and erasure cover it.
4. **Migrate** with `tsp.db.upgrade`, naming the modules you use, and give it `app_url` so the app connects as an ordinary role and row-level security binds ([database roles](../aws/05-sql.md#database-roles)). Every table of your own with an `org_id` needs `tsp.db.org_policy_sql` in its migration.
5. **On each upgrade**, move every tag together and read the CHANGELOG for every version in between.

## B: copy the repository
Use this when you want to change the modules themselves. Upgrades are then merges.

### What to change
| What | Where |
|---|---|
| Domains, GitHub owner and repository, alarm email, monthly budget | `python/apps/infra/config/prod.py` (and `dev.py` if you use it); values marked `CHANGE` |
| Site name, tagline, company, address, contact addresses, share image | `PUBLIC_*` and `SITE_URL` variables, read in `js/packages/landing/src/config.ts` |
| Landing copy and blog | `js/packages/landing/src/content` and `pages` |
| Web app name and wording | `js/packages/web-app/index.html` and `src/i18n` |
| Legal documents | copy `docs/legal/company.example.toml` to `company.toml` ([how](../legal/README.md)), then have a lawyer read them |
| Runtime settings | [settings](../settings.md) |

Every AWS resource is named `tsp-<stage>` (`EnvConfig.prefix`). Keep it, unless two products share one AWS account: then the names collide, so change the prefix in one.

### Dropping a module you will not use
The sample API mounts nearly everything. To take one out:

1. Remove its routers, jobs and compliance hooks from `python/apps/api/src/tsp_api/main.py` (and `worker` if it uses the module).
2. Remove it from `python/apps/api/pyproject.toml`, from `TSP_MIGRATE_MODULES` in `python/apps/api/Dockerfile`, and its tables from `python/apps/api/tests/api_support.py` (`ALL_TABLES`).
3. Remove its web app screens, run `make api-client`, then `make check`.

Do this before the first deployment. Afterwards the module's tables already exist and stay until you drop them yourself.

## Order to switch things on
1. **Locally:** [install](../getting-started.md#work-inside-the-kit), `make up`, then `make check`.
2. **Company and legal:** [company setup](01-company-setup.md), then the legal documents. Payment gateways and app stores ask for published terms, privacy and refund pages.
3. **AWS:** [account setup](../aws/00-account-setup.md), then the [first deployment](../aws/09-ci-cd.md#first-deployment-done-once-by-hand).
4. **Sign-in and email:** [auth](../aws/04-auth.md) and [email](../aws/15-email.md).
5. **Payments:** [test mode first](../aws/14-payments.md), one real purchase there before live keys.
6. **Extras** as you need them: AI gateway, search, crawling, content and paywall. [Settings](../settings.md) says what turns each one on.
7. Work through the [launch checklist](02-launch-checklist.md).
