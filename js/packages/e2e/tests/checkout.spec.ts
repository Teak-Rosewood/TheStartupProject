import { expect, test, type Page } from "@playwright/test";
import { createOrg, newEmail, signIn } from "./support";

const summary = (page: Page) => page.locator("p", { hasText: "Plan:" });
const plan = (page: Page, name: string) => page.getByRole("listitem").filter({ hasText: name });
const payment = (page: Page) => page.getByRole("dialog", { name: "Test payment" });

test.beforeEach(async ({ page }) => {
  await signIn(page, newEmail("buyer"));
  await createOrg(page, `Shop ${Date.now().toString(36)}`);
  await page.getByRole("link", { name: "Billing and invoices" }).click();
  await expect(page.getByRole("heading", { name: "Billing", exact: true })).toBeVisible();
  await expect(summary(page)).toContainText("free · credits: 0");
});

test("buying a credit pack adds the credits once the payment is captured", async ({ page }) => {
  await plan(page, "1,000 credits").getByRole("button", { name: "Choose" }).click();
  await expect(payment(page)).toContainText("Order order_");
  await payment(page).getByRole("button", { name: "Pay" }).click();

  await expect(payment(page)).toBeHidden();
  await expect(page.getByRole("status")).toHaveText("Payment received. Your plan updates in a few seconds.");
  // The page reloads billing a few seconds later; the gateway's webhook has granted the credits by then.
  await expect(summary(page)).toContainText("credits: 1000", { timeout: 15_000 });
  await expect(summary(page)).toContainText("Plan: free");
});

test("subscribing to Pro switches the plan", async ({ page }) => {
  await plan(page, "Pro (monthly)").getByRole("button", { name: "Choose" }).click();
  await expect(payment(page)).toContainText("Subscription sub_");
  await payment(page).getByRole("button", { name: "Pay" }).click();

  await expect(page.getByRole("status")).toHaveText("Payment received. Your plan updates in a few seconds.");
  await expect(summary(page)).toContainText("Plan: pro_monthly", { timeout: 15_000 });
  await expect(summary(page)).toContainText("active");
  await expect(plan(page, "Pro (monthly)").getByRole("button", { name: "Current plan" })).toBeDisabled();
});

test("closing the payment form changes nothing", async ({ page }) => {
  await plan(page, "Pro (monthly)").getByRole("button", { name: "Choose" }).click();
  await payment(page).getByRole("button", { name: "Cancel" }).click();

  await expect(payment(page)).toBeHidden();
  await expect(page.getByRole("status")).toHaveCount(0);
  await page.reload();
  await expect(summary(page)).toContainText("free · credits: 0");
});
