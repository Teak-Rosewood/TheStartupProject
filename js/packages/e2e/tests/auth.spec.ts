import { expect, test } from "@playwright/test";
import { PROVIDER_URL } from "./urls";
import { apiSession, newEmail, signIn } from "./support";

test("signing in through the hosted page lands on the organizations list", async ({ page }) => {
  await signIn(page, newEmail("reader"));
  await expect(page).toHaveURL(/\/app\/?$/);
  await expect(page.getByRole("heading", { name: "Organizations" })).toBeVisible();
  // Tokens stay in sessionStorage, so they end with the tab; none land in localStorage or cookies.
  const stored = await page.evaluate(() => ({ session: Object.keys(sessionStorage), local: Object.keys(localStorage) }));
  expect(stored.session.some((k) => k.startsWith("oidc.user:"))).toBe(true);
  expect(stored.local.filter((k) => k.startsWith("oidc.user:"))).toEqual([]);
  expect((await page.context().cookies()).filter((c) => c.value.startsWith("eyJ"))).toEqual([]);
});

test("a deep link survives the sign-in round trip", async ({ page }) => {
  await signIn(page, newEmail("deeplink"), "/app/settings");
  await expect(page).toHaveURL(/\/app\/settings$/);
  await expect(page.getByRole("heading", { name: "Settings" })).toBeVisible();
});

test("the session survives a reload, and signing out ends it", async ({ page }) => {
  await signIn(page, newEmail("session"));
  await page.reload();
  await expect(page.getByRole("heading", { name: "Organizations" })).toBeVisible();

  await page.getByRole("button", { name: "Sign out" }).click();
  // Logout at the provider returns to the app, which has no session and sends the visitor to sign in.
  await expect(page).toHaveURL((u) => u.href.startsWith(`${PROVIDER_URL}/oauth2/authorize`));
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
});

test("the API rejects a request without a valid token", async ({ request }) => {
  const res = await request.get("/api/me", { headers: { authorization: "Bearer not-a-token" } });
  expect(res.status()).toBe(401);
});

test("the app's sign-in carries the email, so an invited user can accept", async ({ page, request }) => {
  const owner = await apiSession(newEmail("owner"));
  const org = await owner.call<{ id: string }>("POST", "/orgs", { name: `Invite ${Date.now().toString(36)}` });
  const email = newEmail("invitee");
  const invite = await owner.call<{ token: string }>("POST", `/orgs/${org.id}/invites`, { email, role: "member" });

  // Keep the bearer the app itself sends, then accept with it (there is no invitation screen yet).
  const me = page.waitForRequest((r) => r.url().endsWith("/api/me") && r.method() === "GET");
  await signIn(page, email, "/app/settings");
  await expect(page.getByText(`Signed in as ${email}`)).toBeVisible();
  const authorization = (await me).headers()["authorization"];
  const res = await request.post("/api/invites/accept", { headers: { authorization }, data: { token: invite.token } });
  expect(res.status(), await res.text()).toBe(200);
  expect(await res.json()).toMatchObject({ org_id: org.id, role: "member" });
});
