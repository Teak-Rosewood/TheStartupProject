# Growth foundations: `tsp.growth` and the landing site

The waitlist, first-party events, referrals and business metrics (`tsp.growth`, `python/packages/growth`) and the static landing site that collects signups.

## The landing site (`js/packages/landing`)
Astro, static, no framework JavaScript. Pages: home, pricing (from `plans.toml`), blog (Markdown with enforced title and description lengths), and every legal document rendered from `docs/legal` with its **version printed on the page**, so what visitors read is exactly what the consent records refer to.

```bash
cd js && npm ci
make landing          # renders legal, builds, verifies, runs the verifier's own tests
cd js && npm run dev -w @tsp/landing
```
Configure with environment variables (all `PUBLIC_*` are visible in the browser): `SITE_URL`, `PUBLIC_SITE_NAME`, `PUBLIC_TAGLINE`, `PUBLIC_DESCRIPTION`, `PUBLIC_COMPANY`, `PUBLIC_ADDRESS`, `PUBLIC_SUPPORT_EMAIL`, `PUBLIC_SECURITY_EMAIL`, `PUBLIC_APP_URL`, `PUBLIC_STATUS_URL` (your hosted status page, linked from the footer), `PUBLIC_CAPTCHA_SITE_KEY`, `PUBLIC_CAPTCHA_PROVIDER`. Replace the copy in `src/pages/index.astro` using [the positioning one-pager](../startup/07-marketing-playbook.md), and replace `public/og.png` with a real 1200×630 image.

**What the build verifies (and its tests prove it can fail):** every page has one `<h1>`, a title up to 70 characters and a 50–160 character description, a canonical URL on your domain, Open Graph tags and valid JSON-LD; **no inline scripts** (the site's Content-Security-Policy forbids them); **no third-party requests** except your captcha provider; images have alt text; internal links resolve; the footer links terms and privacy; each legal page shows the current document version and has no unfilled `{{placeholder}}`; `robots.txt` points at the sitemap; `security.txt` has a contact and an expiry within a year. CI then runs Lighthouse (performance ≥ 0.9, accessibility ≥ 0.95, SEO ≥ 0.95, best practices ≥ 0.9).

**Hosting.** The deploy workflow builds it with your legal documents and publishes it to the S3 + CloudFront site. CloudFront rewrites `/pricing` to `/pricing/index.html`; the future web app lives under `/app` with a single-page fallback; `/api/*` is never rewritten. Known limit: a missing page is answered by S3 (an XML error), not your 404 page, because a CloudFront custom error response would also mask real 403/404 answers from the API.

**Privacy by default.** Nothing is stored or sent until the visitor allows analytics; Global Privacy Control and Do Not Track count as "no" without asking; the banner offers equal "allow" and "essential only" buttons; the footer reopens it.

## Waitlist with double opt-in
`POST /api/leads` → a confirmation email → the link opens a page with a button (so mail scanners cannot confirm for anyone) → confirmed. Only confirmed addresses become marketing contacts (confirming records marketing consent in `tsp.notify`). Protections: a required consent checkbox whose exact wording is stored with the signup, a honeypot field, rate limits per IP (10/hour) and per address (3/day), Turnstile or hCaptcha when configured (fails closed), the same "check your inbox" answer whether or not the address was already listed, and deletion of signups nobody confirmed within 30 days.

A person's waitlist signup (matched by their email), the events linked to their account and their referral code are personal data too: `tsp.growth.compliance.register_with_compliance(compliance, email_of)` puts them in the data export and removes them with the account.

## First-party events
`POST /api/events` takes up to 50 events:
```json
{"events": [{"name": "signup_completed", "anonymous_id": "…", "path": "/pricing", "properties": {"plan": "pro"}}]}
```
- Names are `snake_case` past-tense; properties are flat and small. **Personal data cannot get in:** keys such as email, phone, name, address, token, card are dropped, as are values that look like an email or phone number.
- A browser opt-out signal makes the endpoint store nothing. Rate limited at 120 requests a minute per address.
- After sign-in, `POST /api/events/identify` attaches the visitor's earlier anonymous events to the account.
- Events older than 400 days are deleted nightly ([retention](../legal/data-retention.md)).

## A/B experiments

`tsp.growth.experiments` needs no table. `Experiment("pricing_page", {"control": 1, "short": 1})` gives each visitor a stable variant (`assign(anonymous_id)`, a hash of the key and the visitor, so the same person sees the same page everywhere; the first variant is the control and weights are relative). When the visitor is shown the test, store `exposure_event(exp, anonymous_id)` with `events.store`: it is an ordinary `experiment_exposed` event with `experiment` and `variant` properties. `readout(session, exp, "signup_completed")` counts visitors by their first exposure and those who then did the goal event, and gives each variant's rate, lift and a two-sided two-proportion p-value against the control. The verdict stays `waiting` until every variant has 100 visitors, then reads `winner`, `loser` or `no difference` at p < 0.05. Stop a test only when you decided its length in advance: checking daily until it turns significant gives false winners.

## Attribution and referrals
Right after sign-up the app sends `POST /api/me/attribution` with the first-touch UTM parameters, referrer host and landing path (stored once on the user, never overwritten) and an optional referral code. `GET /me/referral` returns the user's code (8 characters, no look-alike letters) and how many people it brought. Self-referrals, unknown codes and repeat credits are ignored. What a referral earns is yours to decide (`on_referral` hook).

The web app does this once per account in each browser: it reads what the landing site stored on the same origin (`tsp_ft`, with `ref` as the referral code, and the anonymous id `tsp_aid`), sends it to `/api/me/attribution` and links the anonymous events with `/api/events/identify`. The landing site only stores these after the visitor accepts analytics cookies, so a referral without that consent is not credited. With `build_router(signed_up_at=, signup_window=timedelta(days=7))` the route saves first touch and credits a referral only within that window of the account's creation, so an older account that later opens a friend's link isn't counted; the sample API passes the account's creation time. Settings in the web app shows each person's link (the site's home page with `?ref=` and their code) and how many people joined with it.

## In-app feedback
`POST /api/feedback` takes a bug, an idea, a kind word or anything else from a signed-in person (`kind`: `bug`, `idea`, `praise` or `other`; a message of up to 2,000 characters), ten an hour per person. `tsp.growth.feedback` stores it in `feedback` with the sender and the page it came from, keeping the path only: a query string or fragment can hold a token. It is personal data, so `register_with_compliance` puts it in the person's export and deletes it with their account. Pass `on_feedback` to the router to hear about each message; the sample API mails it to `FEEDBACK_EMAIL` (a shared inbox, template `feedback`) with the sender's address so support can answer. `tsp.growth.admin.GROWTH_VIEWS` (extra `admin`) is a read-only Feedback view in the staff console for the support and superadmin roles, mounted by the sample API. The web app has a Feedback button in its header.

## What's new
The web app's header has a What's new button that lists the newest entries (up to ten, newest first) from `/app/whats-new.json`, a file next to `config.json` in `js/packages/web-app/public`. Add an entry with each release that a customer would notice:

```json
{ "entries": [ { "date": "2026-12-16", "title": "Tell us what you think", "body": "Use the Feedback button at the top of any page." } ] }
```

`date` is `YYYY-MM-DD`; entries without a valid date, title and body are skipped, and a missing or malformed file hides the button. The button is marked until the browser has opened the newest entry (the date is kept in `localStorage` under `tsp:whats-new-seen`); nothing is sent to the server. Because the file is served with the app, a deploy can replace it without a rebuild, like `config.json`. Keep it short and customer-facing; `CHANGELOG.md` stays the full record.

## Get started checklist
An organization's page in the web app opens with a Get started list for owners and admins: invite a teammate, write a first story, choose a plan, create an API key, add a webhook. Each step is ticked from what the organization already has, read through the calls the app already makes, and links to its screen. A step the app cannot read (a module you removed, a role without access) is left off rather than shown as undone. The list disappears once every step is done; "Hide this" hides it for that organization in this browser (`localStorage` key `tsp:onboarding-hidden:<org id>`). Change the steps in `js/packages/web-app/src/onboarding.tsx` to match your product's first steps. To measure activation, count organizations that reach each step from the tables themselves, as in [metrics](../startup/03-metrics.md); the checklist sends nothing.

## Metrics page
Finance and superadmin see MRR, ARR, ARPU, churn, revenue and refunds (30 days), users, sign-ups, waitlist, sign-ups per day and the top events, in the staff console under *Metrics*. Money is totalled per currency, never converted or added together.

The page also lists the 25 organizations whose AI use cost the most in the last 30 days: calls, tokens, credits, estimated provider cost and revenue. Cost needs your provider's prices, as US dollars per million tokens in and out, by the model id the usage records show: `AI_PROVIDER_PRICES='{"model-id": [0.5, 1.5]}'`. It is an estimate: compare it with the provider's bill. Definitions: [metrics](../startup/03-metrics.md).

## Analytics options
First-party events answer the funnel questions with no extra vendor. For session replay, A/B tests or richer dashboards, add PostHog (cloud free tier, or self-hosted) or Plausible, load it **only after analytics consent**, add it to [sub-processors](../legal/subprocessors.md) and widen the site's Content-Security-Policy (`edge.csp`) to allow its host.

## Security header policy
The site gets a strict Content-Security-Policy, HSTS, `X-Frame-Options: DENY`, a referrer policy and a Permissions-Policy from CloudFront; `/api/*` (including the staff console, which needs inline scripts) does not. Override the policy with `edge.csp` if you add a third-party script.
