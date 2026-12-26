# JavaScript packages

npm workspace. Each package lives in `js/packages/<name>`.

| Package | What it is |
|---|---|
| [`landing`](packages/landing) | Astro marketing site: home, pricing, blog, legal pages, SEO, waitlist, consent banner, `security.txt`. See [docs/modules/growth.md](../docs/modules/growth.md). |
| [`web-app`](packages/web-app) | React + Vite single-page app under `/app`: PKCE sign-in, organizations with a get started checklist, members, roles and pending invites, Razorpay or Stripe billing, billing details and cancelling, invoices, API keys, AI usage (cost and latency per model), reader polls on the story review screen, readers' takes review (held takes and appeals), search collections (documents and a test search), website crawling (sources and their pages), files (upload, download and storage used), webhooks, notifications, a feedback form, sign-up attribution and a referral link, a what's new list (`/app/whats-new.json`), consents, data export and deletion. Sign-in settings are read from `/app/config.json` at run time. `npm run dev -w @tsp/web-app` proxies `/api` to localhost:8000. |
| [`api-client`](packages/api-client) | Typed client for the sample API, generated from its OpenAPI schema (`openapi.json`, exported from `python/apps/api`) with [openapi-typescript](https://openapi-ts.dev) and called through [openapi-fetch](https://openapi-ts.dev/openapi-fetch/). Paths, parameters, request bodies and every JSON answer are checked at compile time (`apps/api/tests/test_openapi.py` fails when a route answers with an untyped object); `unwrap` returns the body or throws `ApiError` from the API's error envelope. Regenerate with `make api-client` after changing a route; the `api-client` workflow fails while the committed client is out of date. `@tsp/api-client/webhooks` checks the signature on a webhook delivery (`readWebhookEvent`). |
| [`reader`](packages/reader) | React components for readers: story list with search, topics and months, related stories, article page (body blocks, disclosures, corrections log, reading progress), the before/after position poll and readers' takes, on the generated API client's types. Any product on the kit can use them. |
| [`reader-site`](packages/reader-site) | A sample reader site on `reader`: story archive, article page with corrections and related stories, paywall preview prompt. Copy it as a product's public site. |
| [`e2e`](packages/e2e) | Playwright browser tests for `web-app` (sign-in, checkout, the editor screens) against the real API, with stand-ins for Cognito and Razorpay. `npm test -w @tsp/e2e` after `docker compose up -d` and a web-app build; the `e2e` workflow runs them in CI. |
| [`mobile`](packages/mobile) | Expo starter for iOS and Android: type-checked and bundled in CI, not yet run on a device |

```bash
cd js && npm ci
make -C .. api-client     # regenerate the API client after changing a route
make -C .. landing        # from here: build + verify the landing site
```

## Using `api-client` and `reader` in a product

From 0.4.0, each [release](https://github.com/Teak-Rosewood/TheStartupProject/releases) carries `tsp-api-client-X.Y.Z.tgz` and `tsp-reader-X.Y.Z.tgz`: compiled JavaScript with type declarations, at the kit's version. Neither is on npm. Download them into the product and install from the files:

```bash
mkdir -p vendor
gh release download vX.Y.Z -R Teak-Rosewood/TheStartupProject -p 'tsp-*.tgz' -D vendor
npm install ./vendor/tsp-api-client-X.Y.Z.tgz ./vendor/tsp-reader-X.Y.Z.tgz
```

Commit `vendor/`, or run the download before `npm ci`. `reader` needs `api-client`, so install both together: it names it as an optional peer dependency, which keeps npm from fetching a package of that name from a registry. Installing from files also works with npm 12, which refuses packages from a URL unless told otherwise.

`node js/scripts/pack.mjs <dir>` builds the same tarballs from a checkout, and `node js/scripts/check-pack.mjs` installs them into a new project, type-checks it and runs it (the `js` workflow does this).

`mobile` is deliberately not an npm workspace: it has its own dependencies and `npm ci` here should not pull in React Native. Run it with `cd packages/mobile && npm install && npm start`.
