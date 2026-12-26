# Paywall (`tsp.paywall`)

Metered ("one recipe a week free") or hard paywalls that hold without blocking many readers who share one network. Package: `python/packages/paywall`.

## How a request is decided
In this order: **verified search crawler**, **subscriber**, **item already unlocked**, **valid gift link**, **free quota**, **wall**. `Decision` carries `allowed`, `reason`, `remaining` (-1 when the item is not metered), `wall` (`hard` or `soft`), `require_account` and the cookie to set.

- A `Policy` says how many different items a reader may open per window (`free_items` per `window_days`), for which item types, and whether a free account is required after N anonymous reads. Reopening an item already counted in the window is free.
- **Per topic:** `set_policy(..., per_topic=True)` counts a reader's free items separately for each topic, so "3 free a month" means 3 in each topic. An item counts under its first topic (`Item.topic`; items without one share a bucket); the CMS story route passes it from the story, and a story with several topics is metered by the first. Reads remember their topic (`pw_reads.topic`, migration `paywall_0005`). The `/paywall/status` and `/read` routes take no topic from the client, so a per-topic policy is meant for the CMS flow.
- **Which policy applies:** an organization can have several active policies. For an item, a policy whose `applies_to` names the item's type beats a catch-all one (empty `applies_to`), and among those the newest wins. `set_policy(..., replace=True)` deactivates the organization's other active policies in the same transaction, `deactivate_policy(session, org_id, policy_id)` retires one, and `policies(session, org_id, active_only=True)` lists them newest first. Retired policies stay in `pw_policies` for the record.
- `wall="soft"` still returns `allowed=False`; your page decides whether to show a dismissible prompt or a truncated preview. The server never enforces a soft wall by itself.
- **Anonymous meter:** a first-party, HMAC-signed cookie `pw_m` (HttpOnly, SameSite=Lax, about 13 months). A missing, forged or expired cookie is replaced with a new meter.
- **Cookie cleared on purpose:** a coarse device key (your /24 network or IPv6 /48, browser family and first language, keyed hash) is kept in the cache for 24 hours with the meters seen under it. A visitor with no valid cookie inherits the reads of earlier meters under the same key, and keeps that link in later requests.
- **Shared networks are never walled for their neighbours:** once more than `shared_after` (default 3) different meters appear under one key in a day, the key is ignored and every reader counts on their own meter.
- Signed-in readers count by account plus their anonymous meter, so signing up does not reset the count.

### Know the trade-off
A new person arriving without a cookie on a network the paywall has seen fewer than `shared_after` times looks the same as someone who cleared cookies. So the first few distinct visitors from a small office can be treated as one reader. A higher `shared_after` protects more shared networks and lets more cookie-clearers through. Fully anonymous metering cannot be both exact and fair; for strict control, set `require_account_after` and meter accounts instead.

## Crawlers
Googlebot and Bingbot are accepted only after reverse DNS ends in the engine's documented hostnames and the forward lookup returns the same address (`verify_crawler`). A crawler user agent alone proves nothing. Use `paywall_jsonld(headline, selector)` to emit `isAccessibleForFree: false` markup, so search engines treat the gate as a paywall and not cloaking. DNS is injectable (`Resolver`) and checked on every request; add a cache in front if crawlers are frequent.

## Gifts and pay-per-item
- `Paywall(on_gift=hook)` is called in the caller's transaction when a link is made (`"created"`, by the giver) and when a new reader uses a slot (`"redeemed"`), with a 12-character fingerprint of the token, never the token. The sample API passes `tsp_api.paywall_audit.audit_gift`, which writes `paywall.gift_created` and `paywall.gift_redeemed` audit rows.
- `create_gift(session, user_id, item, max_uses, days)` returns a token for a link such as `…/recipes/x?g=TOKEN`. Only its hash is stored; each reader uses one slot once; at most 10 links per giver per day.
- `add_credits` (call it from your payments receipt hook when someone buys a credit pack) and `unlock` spend one credit to open an item for good. These credits belong to the reader in one publisher's catalogue and are separate from the organization credits in `tsp.payments`.

## Trial extensions and winback offers
Rules live in your plan config and are loaded with `load_offers` (a list, `{"offers": [...]}`, or a JSON file; a typo raises at start-up):

```json
{"offers": [
  {"code": "extend7", "kind": "trial_extension", "days": 7, "before_end_days": 2, "after_end_days": 3, "cooldown_days": 30},
  {"code": "back20", "kind": "winback", "discount_percent": 20, "min_lapsed_days": 30, "max_lapsed_days": 120, "plans": ["pro"]}
]}
```

`Offers(rules, facts, on_offer=)` takes a `facts(session, user_id, org_id) -> Standing` function that reads your billing (`status` of `trialing`, `active`, `ended` or `none`, the plan, `trial_ends_at`, `ended_at`). `check` lists every rule with whether the reader may have it and, if not, a short `code` (`plan`, `used`, `cooldown`, `no_trial`, `too_early`, `too_late`, `subscribed`, `never_subscribed`, `too_recent`, `too_old`) and the reason in words. `grant` records the offer (`pw_offers`, migration `paywall_0005`) or raises `OfferError`; `redeem` marks it used once your payments code has applied it, `void` withdraws it. Each rule has `max_per_user` (default 1), an optional `cooldown_days` since the reader's last offer of any rule, and `valid_days` (default 14) to redeem. `on_offer(session, event, user_id, org_id, rule, grant)` runs in the caller's transaction for `granted`, `redeemed` and `void`, so an audit row (`tsp.audit.record`) commits with the change. The module does not change billing and has no routes; offers are exported and erased with the account.

## Privacy
Reads are personal data for signed-in users: they are exported and erased with the account (`register_with_compliance`). Anonymous meters are not linked to a person. IP addresses are never stored; the cache holds only a keyed hash with a one-day lifetime. Add the `pw_m` cookie to your cookie notice as strictly necessary for the paywall, and mention the device key in the privacy policy.

## HTTP routes (`/api/paywall`)
| Route | Who | What |
|---|---|---|
| `GET /status?org_id&item&type` | anyone | the decision without counting a read |
| `POST /read` | anyone | the decision, and counts the read; set the `pw_m` cookie. Responses are `Cache-Control: private, no-store` |
| `POST /gifts` | signed in | creates a gift link token |
| `POST /unlock` | signed in | spends one credit; 402 when none are left |

`status` and `read` answer with `AccessOut` (`allowed`, `reason`, `remaining`, `wall`, `require_account`; `remaining` is -1 when nothing is metered), `gifts` with `GiftOut` (`token`) and `unlock` with `UnlockOut` (`unlocked`, `newly_unlocked`, `credits`). The generated API client carries these shapes.

Pass `?g=TOKEN` to `status` or `read` to redeem a gift. Do not cache pages that include paywalled content at the edge without varying on the cookie.

## Row-level security
Every paywall table (`pw_policies`, `pw_reads`, `pw_gifts`, `pw_credits`, `pw_unlocks`, and `pw_offers` from `paywall_0005`) has a Postgres policy (migration `paywall_0002`): a transaction sees only the organization set with `tsp.db.scope_org`. `Paywall` sets the scope for you, to the item's organization or the `org_id` it is given. The daily limit on gift links counts a giver's links in every organization, and `purge` and the compliance export and erasure see every organization. Code of your own that queries `pw_*` tables directly must scope first. The paywall tests run entirely as an ordinary role. Rollback: downgrading `paywall_0002` drops the policies and touches no data.

## In the sample API
Set `PAYWALL_SECRET` (32 or more random characters; keep it in Secrets Manager) to turn the routes on. Without it the module is off. When payments are on, the sample builds the paywall with a subscriber check (`Paywall(entitled=...)`, from `tsp_api.subscribers.subscriber_check`): a signed-in reader gets every item with reason `entitled`, unmetered, when an organization they belong to has a subscription that grants access by the payments module's rules (active or authenticated, in the grace period after a failed renewal, or cancelled with paid-for time left). Any paid plan counts; set `SUBSCRIBER_PLANS` (comma separated plan codes) when only some plans should open the paywall, for example reader plans next to a newsroom's own software plan. Engage submissions use the same check. A product with its own idea of a subscriber passes its own function `(session, user_id, org_id) -> bool`. Policies are rows in `pw_policies` (`Paywall.set_policy`). `tsp.paywall.admin.PAYWALL_VIEWS` (extra `admin`) are read-only staff console views of policies, reads, unlocks and reading credits for the support and superadmin roles; the sample API mounts them. Gift links are left out, since their token hashes are secrets.

## Not built
Read counts per day and shared-network detections in the staff console, a bypass for people behind privacy relays, and edge enforcement.
