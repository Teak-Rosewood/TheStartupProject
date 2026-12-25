# Troubleshooting and FAQ

Local-run problems and the questions that come up first. Each answer says where the details live. For what is built and what is known to be broken, read [status](status.md).

## Tests

**Many tests are skipped.**
Tests that need Postgres, Valkey or DynamoDB skip themselves when the service does not answer. Start them again with `docker compose -p thestartupproject up -d postgres valkey dynamodb`; they stop by themselves now and then ([status: running things](status.md#running-things)).

**A test fails with a missing table, or passes alone and fails in the full run.**
Suites drop shared tables while they run. Give each run its own database: create one `TEMPLATE template0` and set `TSP_TEST_DATABASE_URL=postgresql://postgres:test@127.0.0.1:55432/<name>`. New test packages use a private database and uniquely named test files and helper modules, never `conftest` imports across packages ([status](status.md#running-things)).

**`CREATE EXTENSION vector` fails.**
The database image must include pgvector. The repository's `docker-compose.yml` uses `pgvector/pgvector:pg16`; a plain Postgres image does not work for `tsp.vector` ([vector](modules/vector.md)).

**A test of row-level security passes but production leaks, or the reverse.**
Postgres does not apply row-level security to superusers. Run the test as an ordinary role (`tsp.db.provision_app_role`, see the [tutorial](tutorials/first-module.md#5-the-test)); the deployed API connects as `tsp_app` ([AWS: SQL](aws/05-sql.md#database-roles)).

**The gate before a pull request.**
`make check` (ruff, the format check, mypy, pytest) and `make docs-check`, both from the repository root ([status](status.md#running-things)).

## Writing code

**Rows I just added are not found by a job that runs next.**
A job opens its own transaction, so it sees only committed rows. Add the rows in a session that has finished (leave its `async with` block) before running the job. `VectorService.add_document` followed by `ingest` in the same open session leaves the document `pending`.

**A new tenant table fails `test_row_security_coverage`.**
Call `tsp.db.org_policy_sql` in its migration ([tutorial, step 3](tutorials/first-module.md#3-the-migration-with-row-level-security)). The only table left without a policy is `events`, which is not tenant data.

**The API image does not start although the package imports locally.**
Every module the sample API imports must be a dependency in `python/apps/api/pyproject.toml`: the image installs only those, and CI checks the import in a package-only environment ([status](status.md#running-things)).

**A search finds nothing for a Hindi question.**
Hindi full-text matching needs every content word to be in the passage, and cross-language search needs a multilingual embedding model ([vector: languages](modules/vector.md#languages)).

## Merging

**Which files conflict on every merge?**
`python/uv.lock` (keep both sides, then `uv lock`), `python/pyproject.toml` `mypy_path`, `CHANGELOG.md`, `python/apps/api/Dockerfile` (`TSP_MIGRATE_MODULES`) and `python/apps/api/tests/api_support.py` (`ALL_TABLES`) ([status](status.md#running-things)).

## Settings and deploys

**Which environment variable do I need?**
[settings](settings.md) lists every variable the apps and packages read, with its default; `make docs-check` fails when one is missing.

**Can I deploy it today?**
Not without the first-deploy steps in [AWS account setup](aws/00-account-setup.md). Until the repository variables in [CI/CD](aws/09-ci-cd.md) are set, the `deploy`, `drift` and `backup-drill` workflows skip ([status: not done](status.md#not-done)).

**A job worker claims jobs from the wrong queue.**
Upgrade every job worker before enabling the render queue: a worker from before the `queue` column claims jobs from all queues ([status: known issues](status.md#known-issues)).

**Something broke in production.**
[Runbooks](aws/12-runbooks.md).
