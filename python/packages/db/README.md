# tsp-db

Async SQLAlchemy engine/session helpers and Alembic migration runner. Imported as `tsp.db`. See [docs/aws](../../../docs/aws/README.md).

Row-level security binds only a role that is not a superuser or `BYPASSRLS`, so the app connects as its own ordinary role and migrations run as the owner. `upgrade(owner_url, ..., app_url=app_url)` (or `tsp-db migrate --app-url`) migrates and then creates or updates the role in `app_url` with row access only; `role_problems(conn)` says whether a connection would skip the policies. See [docs/aws/05](../../../docs/aws/05-sql.md#database-roles).
