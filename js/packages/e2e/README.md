# @tsp/e2e

Browser end-to-end tests for [`web-app`](../web-app), written with [Playwright](https://playwright.dev). A real Chromium drives the built web app against the real sample API and Postgres. Only the outside services are stand-ins (`stub/server.mjs`):

- **Sign-in:** an OpenID provider that behaves like the Cognito hosted login: discovery, JWKS, a sign-in page that takes any email, the authorization code exchange with PKCE (S256), and logout. Its access tokens carry no email, like Cognito's; its ID tokens do, and the app sends the ID token to the API.
- **Payments:** the Razorpay Orders, Customers and Subscriptions API, a `checkout.js` whose payment form has Pay and Cancel, and signed webhooks (`payment.captured`, `subscription.activated`, `subscription.charged`) sent to the API when Pay is pressed.
- **The edge:** the app origin serves `web-app/dist` under `/app/` with a test `config.json` and forwards `/api` to the API, as CloudFront does.

`stub/api.py` starts the API on a fresh `tsp_e2e` database, migrated with the same modules as the API image, with plans from `plans.toml` and `RAZORPAY_API_BASE` pointing at the stand-in.

| File | What it covers |
|---|---|
| `tests/auth.spec.ts` | Hosted sign-in, deep links through the round trip, reload, sign-out, tokens only in sessionStorage, an invitation accepted with the token the app sends |
| `tests/checkout.spec.ts` | Buying a credit pack, subscribing to Pro, closing the payment form |
| `tests/editor.spec.ts` | Writing a story, submitting it, the two-person approval rule, approving and publishing from the review queue, asking for changes |

## Run

```bash
docker compose up -d                      # Postgres on 55432
cd js && npm ci
npx -w @tsp/e2e playwright install chromium
npm run build -w @tsp/web-app
npm test -w @tsp/e2e                       # starts the API and the stand-ins, then runs the tests
```

The `e2e` workflow runs the same on every change under `js/` or `python/`, and keeps the HTML report and traces when a test fails. Where Playwright cannot download its browser, set `PW_CHROMIUM_PATH` to a Chromium you have.

Outside CI an API or stand-in that is already running is reused. Restart both together: the stand-in makes a new signing key each start, and the API looks for new keys at most once a minute.

Ports: app 4173, sign-in and payments 4180, API 8000 (`E2E_APP_PORT`, `E2E_PROVIDER_PORT`, `E2E_API_PORT`).
