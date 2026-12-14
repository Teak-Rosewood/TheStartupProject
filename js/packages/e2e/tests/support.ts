import { createHash, randomBytes } from "node:crypto";
import { expect, type Page } from "@playwright/test";
import { APP_URL, CLIENT_ID, PROVIDER_URL } from "./urls";

/** A new address per call, so every test starts as a new user with no organizations. */
export function newEmail(who: string): string {
  return `${who}-${Date.now().toString(36)}-${randomBytes(3).toString("hex")}@example.com`;
}

/** Opens `path`, goes through the hosted sign-in page, and waits until the app has the session. */
export async function signIn(page: Page, email: string, path = "/app/"): Promise<void> {
  await page.goto(path);
  await expect(page).toHaveURL((u) => u.href.startsWith(`${PROVIDER_URL}/oauth2/authorize`));
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await page.getByLabel("Email").fill(email);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL((u) => u.origin === APP_URL && !u.pathname.endsWith("/callback"));
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();
}

/** Creates an organization from the Organizations page and opens it. Returns its id. */
export async function createOrg(page: Page, name: string): Promise<string> {
  await page.goto("/app/");
  await page.getByLabel("New organization").fill(name);
  await page.getByRole("button", { name: "Create" }).click();
  await page.getByRole("link", { name }).click();
  await expect(page.getByRole("heading", { name })).toBeVisible();
  return page.url().split("/orgs/")[1].split("/")[0];
}

/** The same sign-in a browser does (authorization code with PKCE), from the test process, for setup
 *  steps that have no screen yet, such as accepting an invitation. */
export async function apiSession(email: string) {
  const b64 = (b: Buffer) => b.toString("base64url");
  const verifier = b64(randomBytes(32));
  const redirect = `${APP_URL}/app/callback`;
  const q = {
    client_id: CLIENT_ID,
    redirect_uri: redirect,
    response_type: "code",
    scope: "openid email profile",
    code_challenge: b64(createHash("sha256").update(verifier).digest()),
    code_challenge_method: "S256",
  };
  const authorize = await fetch(`${PROVIDER_URL}/oauth2/authorize`, {
    method: "POST",
    redirect: "manual",
    body: new URLSearchParams({ ...q, email }),
  });
  const code = new URL(authorize.headers.get("location")!).searchParams.get("code")!;
  const res = await fetch(`${PROVIDER_URL}/oauth2/token`, {
    method: "POST",
    body: new URLSearchParams({ grant_type: "authorization_code", code, client_id: CLIENT_ID, redirect_uri: redirect, code_verifier: verifier }),
  });
  if (!res.ok) throw new Error(`token exchange failed: ${res.status} ${await res.text()}`);
  const tokens = (await res.json()) as { access_token: string; id_token: string };

  /** Calls the API through the app origin. `idToken` sends the ID token, which carries the verified email. */
  async function call<T>(method: string, path: string, body?: unknown, opts: { idToken?: boolean; orgId?: string } = {}): Promise<T> {
    const r = await fetch(`${APP_URL}/api${path}`, {
      method,
      headers: {
        authorization: `Bearer ${opts.idToken ? tokens.id_token : tokens.access_token}`,
        "content-type": "application/json",
        ...(opts.orgId ? { "x-org-id": opts.orgId } : {}),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const text = await r.text();
    if (!r.ok) throw new Error(`${method} ${path}: ${r.status} ${text}`);
    return (text ? JSON.parse(text) : undefined) as T;
  }
  return { call };
}

/** An organization where `owner` writes and `reviewer` is an admin, set up through the API. */
export async function newsroom(owner: string, reviewer: string): Promise<{ orgId: string; name: string }> {
  const name = `Newsroom ${randomBytes(3).toString("hex")}`;
  const o = await apiSession(owner);
  const org = await o.call<{ id: string }>("POST", "/orgs", { name });
  const invite = await o.call<{ token: string }>("POST", `/orgs/${org.id}/invites`, { email: reviewer, role: "admin" });
  const r = await apiSession(reviewer);
  await r.call("POST", "/invites/accept", { token: invite.token }, { idToken: true });
  return { orgId: org.id, name };
}
