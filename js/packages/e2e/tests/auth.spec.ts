import { expect, test } from "@playwright/test";
import { PROVIDER_URL } from "./urls";
import { newEmail, signIn } from "./support";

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
