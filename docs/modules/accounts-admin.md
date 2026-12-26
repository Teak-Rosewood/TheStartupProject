# `tsp.accounts` and `tsp.admin`

Users, organizations, roles, invites and customer API keys (`tsp.accounts`, `python/packages/accounts`), and the staff console (`tsp.admin`, `python/packages/admin`).

## `tsp.accounts` — users, teams, keys
Cognito proves *who someone is*. `tsp.accounts` keeps what your product needs to know about them.

| Table | Purpose |
|---|---|
| `users` | local profile keyed by Cognito `sub`; created on the first request; only a **verified** email is stored; `disabled_at` locks the account out of every route |
| `orgs`, `memberships` | organizations with roles `member` < `admin` < `owner`; the creator is the owner |
| `invites` | emailed invitations; only a hash of the token is stored, single use, 7-day expiry, and the accepting user's verified email must match the invited address |
| `api_keys` | customer keys `tsp_<prefix>_<secret>`; only a SHA-256 hash of the secret is stored; scopes, expiry, last use, revocation |

Rules enforced in the service (and tested): a non-member cannot even learn an organization exists (404, not 403); only owners create, demote or remove owners; the last owner cannot leave; invites can grant `member` or `admin` only; an organization can create at most `Accounts(invites_per_day=50)` invites in any 24 hours, since each can send an email to any address (429 `rate_limited` past it; `None` turns it off, and the sample API reads `INVITES_PER_DAY`, `0` for no cap); an organization cannot hold more members plus open invites than its seat limit (402 `seat_limit`; `Accounts(seat_limit_hook=)` returns the limit or `None`, and the sample API wires `payments.seat_limit`, the current plan's `features["seats"]`, when `ENFORCE_SEATS=1` (off by default, since its free plan says one seat), so a group licence is a plan with a seat count; accepting an invite fails only if the plan was downgraded after it was sent); all mutations write to the audit log.

In the web app, an organization's Members page lists everyone and lets owners and admins invite and remove people, change roles (admins move people between member and admin; owners can also make or change owners), and see invites waiting to be accepted with a Revoke button. The sample API emails each invite with a link to `APP_URL/app/invite?token=…`; that page accepts the invite once the person has signed in (sign-in keeps the token) and opens the organization. The inviter also sees the link once, to send by hand if the email doesn't arrive.

Row-level security: `memberships`, `invites` and `api_keys` show a transaction only the rows of the organization it is scoped to. The lookups that start from something else (a person's own organizations, an invite token, an API key prefix, account export and erasure) look across organizations; `membership` and `list_orgs` give the caller back its own scope, and an accepted invite or a verified key leaves the request scoped to its organization.

Routes (mounted under `/api`): `GET/PATCH /me`, `POST/GET /orgs`, `PATCH/DELETE /orgs/{id}` (rename by an admin; delete by an owner, a soft delete that leaves cancelling billing to you), `GET /orgs/{id}/members`, `PATCH/DELETE /orgs/{id}/members/{sub}`, `GET/POST/DELETE …/invites` (`GET` lists the invites not yet accepted, revoked or expired, admins only), `POST /invites/accept`, `POST/GET/DELETE …/api-keys`. `GET /me` answers with `MeOut` (`sub`, `email`, `name`, `organizations`), `PATCH /me` with `ProfileOut`, `POST /orgs` with `OrgMembership` (`id`, `name`, `slug`, `role`) and `GET /orgs` with a list of `OrgOut` (the same plus `plan`). The team routes declare theirs too: `MemberOut` for members, `RoleOut` for a role change, `InviteOut` (with the token, shown once), `PendingInviteOut` for the waiting list (never the token), `AcceptedOut` for an accepted invite, `NewApiKeyOut` (with the key, shown once) and `ApiKeyOut` for the key list. The generated API client carries these shapes. Dependencies for your own routes: `api.account` (the signed-in local user), `api.org_member("admin")` (path parameter `org_id`), `api.api_key` (machine access with `Authorization: Bearer tsp_…` or `X-API-Key`).
Routes (mounted under `/api`): `GET/PATCH /me`, `POST/GET /orgs`, `GET /orgs/{id}/members`, `PATCH/DELETE /orgs/{id}/members/{sub}`, `POST /orgs/{id}/transfer-ownership` (an owner names another member and confirms with the organization's slug; the owner steps down to admin), `GET/POST/DELETE …/invites` (`GET` lists the invites not yet accepted, revoked or expired, admins only), `POST /invites/accept`, `POST/GET/DELETE …/api-keys`. `GET /me` answers with `MeOut` (`sub`, `email`, `name`, `organizations`), `PATCH /me` with `ProfileOut`, `POST /orgs` with `OrgMembership` (`id`, `name`, `slug`, `role`) and `GET /orgs` with a list of `OrgOut` (the same plus `plan`). The team routes declare theirs too: `MemberOut` for members, `RoleOut` for a role change, `InviteOut` (with the token, shown once), `PendingInviteOut` for the waiting list (never the token), `AcceptedOut` for an accepted invite, `NewApiKeyOut` (with the key, shown once) and `ApiKeyOut` for the key list. The generated API client carries these shapes. Dependencies for your own routes: `api.account` (the signed-in local user), `api.org_member("admin")` (path parameter `org_id`), `api.api_key` (machine access with `Authorization: Bearer tsp_…` or `X-API-Key`).
Routes (mounted under `/api`): `GET/PATCH /me`, `POST/GET /orgs`, `GET /orgs/{id}/members`, `PATCH/DELETE /orgs/{id}/members/{sub}`, `POST /orgs/{id}/members/{sub}/suspend` (with a reason), `…/reactivate` and `…/offboard` (removes the member and revokes the API keys they created; `Accounts(member_offboarded_hook=)` can end sign-in sessions held elsewhere). A suspended member keeps role and seat but is refused everywhere in the organization, and their keys stop working; admins suspend members, owners suspend admins, owners are demoted first, `GET/POST/DELETE …/invites` (`GET` lists the invites not yet accepted, revoked or expired, admins only), `POST /invites/accept`, `POST/GET/DELETE …/api-keys`. `GET /me` answers with `MeOut` (`sub`, `email`, `name`, `organizations`), `PATCH /me` with `ProfileOut`, `POST /orgs` with `OrgMembership` (`id`, `name`, `slug`, `role`) and `GET /orgs` with a list of `OrgOut` (the same plus `plan`). The team routes declare theirs too: `MemberOut` for members, `RoleOut` for a role change, `InviteOut` (with the token, shown once), `PendingInviteOut` for the waiting list (never the token), `AcceptedOut` for an accepted invite, `NewApiKeyOut` (with the key, shown once) and `ApiKeyOut` for the key list. The generated API client carries these shapes. Dependencies for your own routes: `api.account` (the signed-in local user), `api.org_member("admin")` (path parameter `org_id`), `api.api_key` (machine access with `Authorization: Bearer tsp_…` or `X-API-Key`).

> **Send the ID token to the API.** Cognito access tokens carry no email, so invitation matching and the stored email need the ID token as the bearer token. Everything else works with either.

Account deletion ([compliance](compliance.md)): `accounts.register_with_compliance(compliance)` exports the profile, organizations and keys the user created; erasing removes memberships, anonymizes the profile, deletes a sole-member organization, and **refuses** (a recorded failure) while the user is the only owner of an organization that still has members: transfer ownership first.

### Single sign-on

`tsp.accounts.Sso` lets an organization bring its own SAML or OIDC identity provider (Okta, Microsoft Entra ID, Google Workspace). It was built in [#154](https://github.com/Teak-Rosewood/TheStartupProject/issues/154); the data model, service, owner API, sign-in checks, user pool sync, the web app's settings page and email-first sign-in are in. [Setting up single sign-on](../sso-setup.md) walks a customer through Okta, Microsoft Entra ID and Google Workspace.

In the web app, owners and admins see a Single sign-on link next to Webhooks. Owners pick SAML (a metadata URL or the metadata file) or OIDC (issuer, client ID and secret), choose whether people join as members or admins, add email domains with the TXT record to publish, verify them, switch sign-in on, and require it once a domain is verified and they have signed in through the provider once. Admins see the setup but can't change it. Owners also see the details to paste into their identity provider: the SAML single sign-on URL and audience, and the OIDC redirect URI, built from the hosted login domain and user pool.

People whose company has its own sign-in can start at `/app/company-sign-in`: they type their work address, `GET /api/public/sso/route` names the provider, and the hosted login opens it directly with `identity_provider`. An address with no company sign-in gets the usual sign-in. Link to this page from your landing page's sign-in button. If someone signs in another way on a domain that requires company sign-in, the API answers `sso_required` and the web app offers a button that signs them in again through their company.

- **Connection**: one per organization, owner only (`save_connection`, `set_switches`, `delete_connection`). SAML keeps its metadata URL, OIDC its issuer and client ID, both `https://`; a client secret never goes in the table. It starts switched off.
- **Domains**: an owner claims an email domain (`add_domain`) and adds a TXT record at `_tsp-sso.<domain>` with the value it returns, then calls `verify_domain`. Only verified domains count, a verified domain belongs to one organization, and public mail providers (gmail.com and the like) are refused.
- **Signing in**: `route(email)` says which identity provider an address signs in with, and whether the organization requires it. After a sign-in through that provider, `join` adds the person with the connection's default role (member or admin). The provider can claim any address, so only addresses on the organization's own verified domains are let in. On those domains the connection's address counts as verified even when the user pool says it is not (SAML, and OIDC providers that send no `email_verified`). Google and Apple sign-ins rely on the provider's `email_verified`, which the user pool maps.
- **API**: `GET`/`PUT`/`PATCH`/`DELETE /api/orgs/{org_id}/sso` for the connection and its switches, `GET`/`POST /api/orgs/{org_id}/sso/domains`, `POST .../domains/{domain}/verify` and `DELETE .../domains/{domain}`. Errors are `invalid_sso` (400) and `domain_taken` (409).
- **Sign-in**: `GET /api/public/sso/route?email=` (no sign-in, limited to 30 lookups a minute per address) tells an email-first sign-in page which provider to send someone to and whether it is required; it never names the organization. Every signed-in request is then checked: a token issued through an organization's provider (Cognito's `identities` claim, or the `sso-…_` username on access tokens) joins that organization, and any other sign-in with an address on a domain that requires single sign-on gets 403 `sso_required`.
- **User pool**: with `TSP_SSO_FEDERATION=1` and `COGNITO_USER_POOL_ID` set, `tsp.accounts.federation.CognitoFederation` creates or updates the Cognito identity provider when a connection is saved (an OIDC `client_secret` goes to the pool only), adds it to the app clients in `AUTH_CLIENT_IDS` only while the connection is on, and removes it when the connection is deleted. On start the API offers every switched-on connection again (`Sso.resync`), because a deploy that changes an app client resets its providers. A refusal from Cognito leaves the database unchanged. On AWS, `auth.sso: True` in the environment config sets the flag and grants the task role `cognito-idp` Create/Describe/Update/DeleteIdentityProvider and Describe/UpdateUserPoolClient on this pool only.
- **Requiring it**: needs the connection on and a verified domain, and an owner whose own address is on that domain must be signed in through the provider when they switch it on, so a broken setup cannot lock them out; removing the last verified domain or switching the connection off drops the requirement, so nobody is locked out.

## `tsp.admin` — the staff console
Server-rendered (SQLAdmin) at **`/api/admin`**, in the same service, so it adds no infrastructure and reuses the CloudFront `/api/*` behavior and the origin check.

**Sign-in.** A separate Cognito pool (`<prefix>-staff`): no self sign-up, administrators create users, **TOTP MFA required**, 14-character passwords, 8-hour sessions. The console is a confidential OAuth client (authorization code + PKCE + state + nonce); the client secret lives in Secrets Manager and is injected into the container, and the session cookie is signed with a key derived from it. Customers can never become staff, because staff are not in their pool. The session cookie is `SameSite=Lax` (the return from Cognito is a cross-site navigation, which `Strict` would break), `Secure`, `HttpOnly`, and every form carries a CSRF token. Optional: restrict to your office or VPN with `admin.allowed_cidrs`.

**Roles** are the staff pool's groups; the highest one held applies.

| Role | Can view | Can do |
|---|---|---|
| `support` | users, orgs, memberships, invites, consents, data requests, API keys (no secrets), audit log | disable/enable a user, sign a user out, cancel a pending deletion |
| `finance` | users, orgs, memberships | (billing views arrive with payments) |
| `superadmin` | everything | everything, including executing an account deletion |

**Writes are never free-form.** The model views are read-only. Changes go through *Staff actions*: a form requiring the target, an action your role allows, a reason of at least 10 characters (put the ticket number), and a CSRF token. Each run is written to the append-only audit log with your name, role, IP and reason. **Opening a record's detail page is also audited** (`admin.viewed`); if the audit write fails, the page is not shown. There is no impersonation.

### Create the first staff user
After the first deploy:
```bash
POOL=$(aws cloudformation describe-stacks --stack-name prod-tsp-prod-backend --region ap-south-1 \
  --query "Stacks[0].Outputs[?OutputKey=='StaffPoolId'].OutputValue" --output text)
aws cognito-idp admin-create-user --region ap-south-1 --user-pool-id $POOL --username you@example.com \
  --user-attributes Name=email,Value=you@example.com Name=email_verified,Value=true \
  --desired-delivery-mediums EMAIL
aws cognito-idp admin-add-user-to-group --region ap-south-1 --user-pool-id $POOL --username you@example.com --group-name superadmin
```
Open the console URL (stack output `StaffConsoleUrl`), sign in with the temporary password, set a new one, and register an authenticator app. Keep at least two `superadmin` users, and remove access the day someone leaves.

### Extending it
Add a `ModelView` in `tsp/admin/views.py` (read-only), grant it to roles in `roles.py`, and add reasoned write operations to `actions.py`. Later modules (payments, flags) register their own views the same way.

### Limits to know
- The audit log is append-only to the application, but a database owner can drop its trigger; give the app a less privileged database role as you grow.
- The console has no session list or force-logout across devices; rotating the staff client secret signs everyone out.
- Bulk CSV export is disabled on purpose (personal data); enable it for `superadmin` only if you must, and audit it.

## Organization settings
`tsp.accounts.OrgSettings(accounts)` is a typed settings store per organization. Register each setting once at start-up (`register("digest.hour", int, default=8, description=...)`; the type is anything pydantic accepts), then `get`, `all`, `set` (admins; validated, coerced to the type, never null), `reset` (back to the default) and `history` (admins; before and after of every change, newest first). Changes are audited (`org.setting_changed`, `org.setting_reset`); a change to the same value writes nothing. Tables `org_settings` and `org_setting_history` (migration `accounts_0006`) have row-level security. No HTTP routes yet: an app exposes the settings it wants its admins to change.

