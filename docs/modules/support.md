# Customer support desk (`tsp.support`)

A small ticket desk for a product's own customers: no separate help-desk subscription for the first months.

## What it does
- A customer (any organization member) opens a ticket with a subject and message, follows the thread and replies. A reply reopens a pending or solved ticket; a closed ticket is final.
- Staff see one queue across organizations, ordered by response deadline, and can filter by status, assignee, unassigned and overdue. They reply to the customer or leave an internal note the customer never sees, assign, change status and priority.
- Each ticket gets a first-response deadline from its priority (`Policy`: urgent 1 h, high 4 h, normal 24 h, low 72 h by default). The deadline follows a priority change until someone has answered. `stats()` reports counts by status, tickets past their deadline and the mean time to first answer.
- A customer-visible staff reply moves the ticket to `pending` (waiting for the customer). Solved tickets become closed after `Policy.close_solved_after` (7 days) when you run `close_stale_solved` from a job.
- Every staff action writes an audit row (`support.reply`, `support.note`, `support.assigned`, `support.status`, `support.priority`).
- Both tables have row-level security: a customer's transaction sees only its own organization's tickets, staff calls use `all_orgs_scope`.

## Wiring
```python
from tsp.support import Support, build_router, build_staff_router, migrations_path
from tsp.support.compliance import register_with_compliance

support = Support()
app.include_router(build_router(support, accounts_org_member, db_session), prefix="/api")
app.include_router(build_staff_router(support, require_support_agent, admin_session), prefix="/api")
register_with_compliance(compliance)   # export and erase a person's tickets
```
Migrate with `tsp.db.upgrade(modules=["tsp.support"])`. The staff router needs a dependency that returns the signed-in agent (an object with `sub`) or raises 403, and a session that sees all organizations (`scope_engine_to_all_orgs`).

The sample API does not mount it yet. Notifying the customer by email when staff reply is also left to you: call `tsp.notify` after `staff_reply`.

## Endpoints
Customer: `POST/GET /orgs/{org}/support/tickets`, `GET /orgs/{org}/support/tickets/{id}`, `POST .../{id}/replies`. Staff: `GET /support/queue`, `GET /support/stats`, `GET /support/tickets/{id}`, `POST /support/tickets/{id}/replies` (`internal: true` for a note), `PUT .../assignee`, `PATCH .../{id}` (status, priority).

## Erasure
Tickets a person opened are deleted with their messages when their account is deleted; their messages on other people's tickets stay, with the author and text removed.
