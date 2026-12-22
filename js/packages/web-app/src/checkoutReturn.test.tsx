import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AccountApi, Checkout } from "./account";
import * as checkout from "./checkout";
import { CHECKOUT_ORG_KEY, startStripeCheckout, takeCheckoutOrg } from "./checkout";
import { CheckoutReturn, RETURN_NOTICES } from "./checkoutReturn";
import { BillingPage } from "./pages";
import * as session from "./session";

const stripe = (url: unknown = "https://checkout.stripe.com/c/pay/cs_1"): Checkout => ({
  provider: "stripe", kind: "order", checkout: { url, session_id: "cs_1" },
});

function withSession(api: Partial<AccountApi>) {
  vi.spyOn(session, "useSession").mockReturnValue({
    cfg: { razorpayScript: "" } as never, api: api as AccountApi, client: {} as never, reload: async () => {}, signOut: async () => {},
    me: { sub: "s", email: "a@b.c", name: null, organizations: [{ id: "o1", name: "Acme", slug: "acme", role: "owner" }] },
  });
}
const billingApi = (over: Partial<AccountApi> = {}): Partial<AccountApi> => ({
  plans: async () => [{ code: "pro", name: "Pro", amount: 49900, currency: "INR", interval: "month" } as never],
  billing: async () => ({ plan: null, features: {}, subscription_status: null, valid_until: null, credits: 0 }),
  invoices: async () => [],
  billingProfile: async () => null,
  ...over,
});

beforeEach(() => sessionStorage.clear());
afterEach(() => vi.restoreAllMocks());

describe("stripe checkout", () => {
  it("remembers the organization and goes to Stripe's page", () => {
    const go = vi.fn();
    startStripeCheckout(stripe(), "o1", go);
    expect(go).toHaveBeenCalledWith("https://checkout.stripe.com/c/pay/cs_1");
    expect(sessionStorage.getItem(CHECKOUT_ORG_KEY)).toBe("o1");
    expect(takeCheckoutOrg()).toBe("o1");
    expect(takeCheckoutOrg()).toBeNull(); // used once
  });

  it("refuses an answer without a safe address", () => {
    expect(() => startStripeCheckout(stripe("javascript:alert(1)"), "o1", vi.fn())).toThrow(/address is missing/);
    expect(() => startStripeCheckout(stripe(null), "o1", vi.fn())).toThrow(/address is missing/);
  });

  it("billing sends a Stripe checkout to Stripe instead of Razorpay", async () => {
    const start = vi.spyOn(checkout, "startStripeCheckout").mockImplementation(() => {});
    const razorpay = vi.spyOn(checkout, "openRazorpay");
    const co = stripe();
    withSession(billingApi({ checkout: async () => co }));
    render(
      <MemoryRouter initialEntries={["/orgs/o1/billing"]}>
        <Routes><Route path="/orgs/:orgId/billing" element={<BillingPage />} /></Routes>
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Choose" }));
    await waitFor(() => expect(start).toHaveBeenCalledWith(co, "o1", undefined, expect.anything()));
    expect(razorpay).not.toHaveBeenCalled();
  });
});

describe("returning from checkout", () => {
  const app = (path: string) =>
    render(
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/billing/success" element={<CheckoutReturn status="success" />} />
          <Route path="/billing/cancelled" element={<CheckoutReturn status="cancelled" />} />
          <Route path="/orgs/:orgId/billing" element={<BillingPage />} />
        </Routes>
      </MemoryRouter>,
    );

  it("goes back to the organization's billing page with a note", async () => {
    withSession(billingApi());
    sessionStorage.setItem(CHECKOUT_ORG_KEY, "o1");
    app("/billing/success");
    expect(await screen.findByText(RETURN_NOTICES.success)).toBeTruthy();
    expect(await screen.findByText("Billing")).toBeTruthy();
    expect(sessionStorage.getItem(CHECKOUT_ORG_KEY)).toBeNull();
  });

  it("says so when this tab didn't start the checkout", () => {
    withSession(billingApi());
    app("/billing/cancelled");
    expect(screen.getByText(RETURN_NOTICES.cancelled)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Your organizations" })).toBeTruthy();
  });
});
