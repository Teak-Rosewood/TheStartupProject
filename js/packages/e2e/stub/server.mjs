// Stand-ins for the outside services the web app talks to, so browser tests run end to end on one machine.
//
// Two listeners:
// - the app origin (E2E_APP_PORT, default 4173) serves the built web app under /app/ with a test
//   config.json and forwards /api/* to the real API (E2E_API_URL), the way CloudFront does in production;
// - the provider origin (E2E_PROVIDER_PORT, default 4180) plays Cognito (OpenID discovery, JWKS, a hosted
//   sign-in page, the PKCE token exchange, logout) and Razorpay (the Orders, Customers and Subscriptions
//   API, checkout.js, and signed webhooks back to the API).
//
// Only node's standard library; nothing here is meant for production.
import { createHash, createHmac, generateKeyPairSync, randomBytes, sign } from "node:crypto";
import { readFile, stat } from "node:fs/promises";
import { createServer, request as httpRequest } from "node:http";
import { dirname, extname, join, normalize, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const env = process.env;
const APP_PORT = Number(env.E2E_APP_PORT ?? 4173);
const PROVIDER_PORT = Number(env.E2E_PROVIDER_PORT ?? 4180);
const API_URL = new URL(env.E2E_API_URL ?? `http://127.0.0.1:${env.E2E_API_PORT ?? 8000}`);
const DIST = resolve(env.E2E_WEB_APP_DIST ?? join(here, "../../web-app/dist"));
const ISSUER = `http://127.0.0.1:${PROVIDER_PORT}`;
const APP_ORIGIN = `http://127.0.0.1:${APP_PORT}`;
const CLIENT_ID = env.E2E_CLIENT_ID ?? "e2e-web";
const RZP_KEY_ID = env.RAZORPAY_KEY_ID ?? "rzp_test_e2e";
const RZP_KEY_SECRET = env.RAZORPAY_KEY_SECRET ?? "e2e-key-secret";
const RZP_WEBHOOK_SECRET = env.RAZORPAY_WEBHOOK_SECRET ?? "e2e-webhook-secret";

// ---- small helpers ---------------------------------------------------------------------------

const b64url = (buf) => Buffer.from(buf).toString("base64url");
const sha256 = (s) => createHash("sha256").update(s).digest();
const hmacHex = (secret, s) => createHmac("sha256", secret).update(s).digest("hex");
const escape = (s) => String(s).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

function send(res, status, body, headers = {}) {
  const isJson = typeof body === "object" && !Buffer.isBuffer(body);
  res.writeHead(status, {
    "content-type": isJson ? "application/json" : "text/plain; charset=utf-8",
    "cache-control": "no-store",
    ...headers,
  });
  res.end(isJson ? JSON.stringify(body) : body);
}

async function readBody(req) {
  const chunks = [];
  for await (const c of req) chunks.push(c);
  return Buffer.concat(chunks);
}

async function form(req) {
  return Object.fromEntries(new URLSearchParams((await readBody(req)).toString()));
}

async function json(req) {
  const raw = (await readBody(req)).toString();
  return raw ? JSON.parse(raw) : {};
}

// ---- identity provider (Cognito stand-in) ---------------------------------------------------

const { privateKey, publicKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
const KID = `e2e-${randomBytes(4).toString("hex")}`; // new per start, so a running API fetches the new key
const JWK = { ...publicKey.export({ format: "jwk" }), kid: KID, alg: "RS256", use: "sig" };

function jwt(claims) {
  const head = b64url(JSON.stringify({ alg: "RS256", kid: KID, typ: "JWT" }));
  const body = b64url(JSON.stringify(claims));
  const sig = sign("sha256", Buffer.from(`${head}.${body}`), privateKey);
  return `${head}.${body}.${b64url(sig)}`;
}

/** The same email always gets the same subject, like a returning Cognito user. */
const subFor = (email) => `e2e-${sha256(email.toLowerCase()).toString("hex").slice(0, 24)}`;

const codes = new Map(); // code -> {email, challenge, redirectUri, nonce}

function tokens(grant) {
  const now = Math.floor(Date.now() / 1000);
  const sub = subFor(grant.email);
  const common = { iss: ISSUER, sub, iat: now, auth_time: now, exp: now + 3600 };
  return {
    token_type: "Bearer",
    expires_in: 3600,
    access_token: jwt({
      ...common,
      token_use: "access",
      client_id: CLIENT_ID,
      scope: "openid email profile",
      username: sub, // like Cognito's, the access token carries no email
    }),
    id_token: jwt({
      ...common,
      token_use: "id",
      aud: CLIENT_ID,
      email: grant.email,
      email_verified: true,
      "cognito:username": sub,
      ...(grant.nonce ? { nonce: grant.nonce } : {}),
    }),
  };
}

function signInPage(params, error) {
  const hidden = Object.entries(params)
    .filter(([k]) => k !== "email")
    .map(([k, v]) => `<input type="hidden" name="${escape(k)}" value="${escape(v)}">`)
    .join("");
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Sign in</title></head><body>
<main><h1>Sign in</h1>
${error ? `<p role="alert">${escape(error)}</p>` : ""}
<form method="post" action="/oauth2/authorize">${hidden}
<label>Email <input name="email" type="email" autocomplete="email" required></label>
<button>Sign in</button></form></main></body></html>`;
}

// ---- payment gateway (Razorpay stand-in) ----------------------------------------------------

const orders = new Map(); // order id -> order
const subscriptions = new Map(); // subscription id -> subscription
const gatewayId = (prefix) => `${prefix}_${randomBytes(7).toString("hex")}`;

function authorised(req) {
  const expected = `Basic ${Buffer.from(`${RZP_KEY_ID}:${RZP_KEY_SECRET}`).toString("base64")}`;
  return req.headers.authorization === expected;
}

/** Signs and delivers a webhook the way Razorpay does (HMAC-SHA256 of the raw body). */
async function deliver(event, payload) {
  const body = JSON.stringify({ entity: "event", event, payload, created_at: Math.floor(Date.now() / 1000) });
  const res = await fetch(new URL("/api/webhooks/razorpay", API_URL), {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-razorpay-signature": hmacHex(RZP_WEBHOOK_SECRET, body),
      "x-razorpay-event-id": `evt_${randomBytes(8).toString("hex")}`,
    },
    body,
  });
  if (!res.ok) throw new Error(`webhook ${event}: HTTP ${res.status} ${await res.text()}`);
}

/** What happens when the customer presses Pay in checkout.js: the gateway captures the money, tells the
 *  API through its webhook, and hands the browser the signed values Checkout.js normally returns. */
async function pay({ order_id, subscription_id }) {
  const paymentId = gatewayId("pay");
  if (order_id) {
    const order = orders.get(order_id);
    if (!order) throw new Error(`unknown order ${order_id}`);
    order.status = "paid";
    await deliver("payment.captured", {
      payment: {
        entity: {
          id: paymentId,
          order_id,
          amount: order.amount,
          currency: order.currency,
          status: "captured",
          method: "upi",
          notes: order.notes,
        },
      },
    });
    return {
      razorpay_payment_id: paymentId,
      razorpay_order_id: order_id,
      razorpay_signature: hmacHex(RZP_KEY_SECRET, `${order_id}|${paymentId}`),
    };
  }
  const sub = subscriptions.get(subscription_id);
  if (!sub) throw new Error(`unknown subscription ${subscription_id}`);
  const now = Math.floor(Date.now() / 1000);
  Object.assign(sub, { status: "active", current_start: now, current_end: now + 30 * 86400 });
  await deliver("subscription.activated", { subscription: { entity: sub } });
  await deliver("subscription.charged", {
    subscription: { entity: sub },
    payment: {
      entity: { id: paymentId, amount: sub.amount, currency: "INR", status: "captured", method: "card", notes: sub.notes },
    },
  });
  return {
    razorpay_payment_id: paymentId,
    razorpay_subscription_id: subscription_id,
    razorpay_signature: hmacHex(RZP_KEY_SECRET, `${paymentId}|${subscription_id}`),
  };
}

/** Plays Checkout.js: a modal with the amount and Pay / Cancel, calling back like the real script. */
const CHECKOUT_JS = `(() => {
  const gateway = ${JSON.stringify(ISSUER)};
  window.Razorpay = class {
    constructor(opts) { this.opts = opts; }
    open() {
      const o = this.opts;
      const box = document.createElement("div");
      box.setAttribute("role", "dialog");
      box.setAttribute("aria-label", "Test payment");
      box.style.cssText = "position:fixed;inset:20% 30%;background:#fff;border:2px solid #333;padding:1em;z-index:9999";
      const what = o.order_id ? "Order " + o.order_id : "Subscription " + o.subscription_id;
      box.innerHTML = '<h2>Test payment</h2><p class="what"></p><p class="error" role="alert"></p>' +
        '<button class="pay">Pay</button> <button class="cancel">Cancel</button>';
      box.querySelector(".what").textContent = what + (o.amount ? " · " + o.amount + " " + o.currency : "");
      const close = () => box.remove();
      box.querySelector(".cancel").onclick = () => { close(); o.modal && o.modal.ondismiss && o.modal.ondismiss(); };
      box.querySelector(".pay").onclick = async () => {
        const res = await fetch(gateway + "/checkout/pay", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ key: o.key, order_id: o.order_id, subscription_id: o.subscription_id }),
        });
        const body = await res.json();
        if (!res.ok) { box.querySelector(".error").textContent = body.error; return; }
        close();
        o.handler(body);
      };
      document.body.appendChild(box);
    }
  };
})();`;

const CORS = {
  "access-control-allow-origin": APP_ORIGIN,
  "access-control-allow-methods": "POST, GET",
  "access-control-allow-headers": "content-type",
};

async function provider(req, res) {
  const url = new URL(req.url, ISSUER);
  const path = url.pathname;

  if (req.method === "OPTIONS") return send(res, 204, "", CORS);
  if (path === "/health") return send(res, 200, { ok: true });

  // -- OpenID Connect
  if (path === "/.well-known/openid-configuration") {
    return send(res, 200, {
      issuer: ISSUER,
      authorization_endpoint: `${ISSUER}/oauth2/authorize`,
      token_endpoint: `${ISSUER}/oauth2/token`,
      jwks_uri: `${ISSUER}/.well-known/jwks.json`,
      userinfo_endpoint: `${ISSUER}/oauth2/userInfo`,
      response_types_supported: ["code"],
      subject_types_supported: ["public"],
      id_token_signing_alg_values_supported: ["RS256"],
      code_challenge_methods_supported: ["S256"],
    }, { "access-control-allow-origin": "*" });
  }
  if (path === "/.well-known/jwks.json") return send(res, 200, { keys: [JWK] }, { "access-control-allow-origin": "*" });
  if (path === "/oauth2/authorize" && req.method === "GET") {
    const p = Object.fromEntries(url.searchParams);
    if (p.client_id !== CLIENT_ID) return send(res, 400, "unknown client_id");
    if (p.redirect_uri !== `${APP_ORIGIN}/app/callback`) return send(res, 400, "redirect_uri is not registered");
    if (p.code_challenge_method !== "S256" || !p.code_challenge) return send(res, 400, "PKCE (S256) is required");
    return send(res, 200, signInPage(p), { "content-type": "text/html; charset=utf-8" });
  }
  if (path === "/oauth2/authorize" && req.method === "POST") {
    const p = await form(req);
    if (!/^[^@\s]+@[^@\s]+$/.test(p.email ?? "")) {
      return send(res, 200, signInPage(p, "Enter an email address."), {
        "content-type": "text/html; charset=utf-8",
      });
    }
    const code = randomBytes(16).toString("hex");
    codes.set(code, { email: p.email, challenge: p.code_challenge, redirectUri: p.redirect_uri, nonce: p.nonce });
    const back = new URL(p.redirect_uri);
    back.searchParams.set("code", code);
    if (p.state) back.searchParams.set("state", p.state);
    res.writeHead(302, { location: back.toString() });
    return res.end();
  }
  if (path === "/oauth2/token" && req.method === "POST") {
    const p = await form(req);
    const grant = codes.get(p.code);
    codes.delete(p.code); // single use
    const bad = (why) => send(res, 400, { error: "invalid_grant", error_description: why }, CORS);
    if (p.grant_type !== "authorization_code" || !grant) return bad("unknown or used code");
    if (p.client_id !== CLIENT_ID || p.redirect_uri !== grant.redirectUri) return bad("client or redirect mismatch");
    if (b64url(sha256(p.code_verifier ?? "")) !== grant.challenge) return bad("PKCE verifier does not match");
    return send(res, 200, tokens(grant), CORS);
  }
  if (path === "/logout") {
    const to = url.searchParams.get("logout_uri");
    if (url.searchParams.get("client_id") !== CLIENT_ID || !to?.startsWith(`${APP_ORIGIN}/app/`)) {
      return send(res, 400, "logout_uri is not registered");
    }
    res.writeHead(302, { location: to });
    return res.end();
  }

  // -- Razorpay
  if (path === "/checkout.js") return send(res, 200, CHECKOUT_JS, { "content-type": "text/javascript" });
  if (path === "/checkout/pay" && req.method === "POST") {
    try {
      return send(res, 200, await pay(await json(req)), CORS);
    } catch (e) {
      return send(res, 400, { error: String(e.message ?? e) }, CORS);
    }
  }
  if (path.startsWith("/v1/")) {
    if (!authorised(req)) return send(res, 401, { error: { code: "BAD_REQUEST_ERROR", description: "Authentication failed" } });
    const body = await json(req);
    if (path === "/v1/customers" && req.method === "POST") {
      return send(res, 200, { id: gatewayId("cust"), entity: "customer", name: body.name, email: body.email });
    }
    if (path === "/v1/orders" && req.method === "POST") {
      const order = { id: gatewayId("order"), entity: "order", status: "created", ...body };
      orders.set(order.id, order);
      return send(res, 200, order);
    }
    if (path === "/v1/subscriptions" && req.method === "POST") {
      const sub = {
        id: gatewayId("sub"),
        entity: "subscription",
        status: "created",
        plan_id: body.plan_id,
        total_count: body.total_count,
        notes: body.notes ?? {},
        amount: Number(env.E2E_SUBSCRIPTION_AMOUNT ?? 99900),
      };
      subscriptions.set(sub.id, sub);
      return send(res, 200, sub);
    }
    const cancel = path.match(/^\/v1\/subscriptions\/([^/]+)\/cancel$/);
    if (cancel && req.method === "POST") {
      const sub = subscriptions.get(cancel[1]);
      if (!sub) return send(res, 404, { error: { description: "no such subscription" } });
      sub.status = "cancelled";
      return send(res, 200, sub);
    }
  }
  return send(res, 404, "not found");
}

// ---- the app origin: built web app + /api forwarded to the API --------------------------------

const TYPES = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript",
  ".css": "text/css",
  ".json": "application/json",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".ico": "image/x-icon",
  ".woff2": "font/woff2",
};

const CONFIG = {
  issuer: ISSUER,
  clientId: CLIENT_ID,
  hostedLoginUrl: ISSUER,
  razorpayScript: `${ISSUER}/checkout.js`,
};

function forward(req, res) {
  const out = httpRequest(
    {
      host: API_URL.hostname,
      port: API_URL.port,
      method: req.method,
      path: req.url,
      headers: { ...req.headers, host: API_URL.host },
    },
    (up) => {
      res.writeHead(up.statusCode ?? 502, up.headers);
      up.pipe(res);
    },
  );
  out.on("error", (e) => send(res, 502, { error: { type: "bad_gateway", message: `API unreachable: ${e.message}` } }));
  req.pipe(out);
}

async function app(req, res) {
  const url = new URL(req.url, APP_ORIGIN);
  if (url.pathname.startsWith("/api/")) return forward(req, res);
  if (url.pathname === "/health") return send(res, 200, { ok: true });
  if (url.pathname === "/" || url.pathname === "/app") {
    res.writeHead(302, { location: "/app/" });
    return res.end();
  }
  if (!url.pathname.startsWith("/app/")) return send(res, 404, "not found");
  if (url.pathname === "/app/config.json") return send(res, 200, CONFIG);
  const rel = normalize(decodeURIComponent(url.pathname.slice("/app/".length)));
  const file = join(DIST, rel);
  if (!file.startsWith(DIST)) return send(res, 400, "bad path");
  const isFile = rel && (await stat(file).then((s) => s.isFile(), () => false));
  // Unknown paths get index.html so the router can handle deep links, as CloudFront is set up to do.
  const target = isFile ? file : join(DIST, "index.html");
  try {
    const body = await readFile(target);
    res.writeHead(200, { "content-type": TYPES[extname(target)] ?? "application/octet-stream" });
    res.end(body);
  } catch {
    send(res, 500, `web app not built: run \`npm run build -w @tsp/web-app\` (looked in ${DIST})`);
  }
}

const listen = (handler, port) =>
  new Promise((ok) =>
    createServer((req, res) =>
      Promise.resolve(handler(req, res)).catch((e) => {
        console.error(e);
        if (!res.headersSent) send(res, 500, String(e));
      }),
    ).listen(port, "127.0.0.1", ok),
  );

await listen(provider, PROVIDER_PORT);
await listen(app, APP_PORT);
console.log(`e2e stand-ins: app ${APP_ORIGIN}/app/ (API ${API_URL.origin}), sign-in and payments ${ISSUER}`);
