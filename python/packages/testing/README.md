# tsp-testing

Helpers for the tests of kit modules and of products built on them (`tsp.testing`).

```python
from tsp.testing import app_role, make_org, make_story, make_user, migrated_database

url = await migrated_database(BASE_URL, "my_suite", ["tsp.audit", "tsp.accounts", "tsp.cms"])
db = Database(url)
stop = await app_role(db, "my_suite_app")  # every transaction runs as an ordinary role
async with db.session() as s:
    owner = await make_user(s, "alice")
    org = await make_org(s, owner.sub, "Acme")
    story = await make_story(s, org.id, "hello", title="Hello")
```

`BASE_URL` is a database URL on a server you may create databases on (`TSP_TEST_DATABASE_URL` in the kit). Each suite should use a database of its own: other suites drop shared tables while they run. See [status: running things](../../../docs/status.md#running-things).
