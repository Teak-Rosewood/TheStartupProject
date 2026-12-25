import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { AccountApi } from "./account";
import { BillingPage, Keys, Orgs, Settings } from "./pages";
import * as session from "./session";

function withSession(api: Partial<AccountApi>, orgs = [{ id: "o1", name: "Acme", slug: "acme", role: "owner" }]) {
  vi.spyOn(session, "useSession").mockReturnValue({
    cfg: {} as never, api: api as AccountApi, client: {} as never, reload: async () => {}, signOut: async () => {},
    me: { sub: "s", email: "a@b.c", name: null, organizations: orgs },
  });
}

describe("pages", () => {
  it("lists organizations with links", () => {
    withSession({});
    render(<MemoryRouter><Orgs /></MemoryRouter>);
    expect(screen.getByRole("link", { name: "Acme" }).getAttribute("href")).toBe("/orgs/o1");
  });

  it("hides revoked API keys", async () => {
    withSession({
      apiKeys: async () => [
        { id: "1", name: "live", prefix: "tsp_ab", scopes: [], last_used_at: null, revoked_at: null },
        { id: "2", name: "old", prefix: "tsp_cd", scopes: [], last_used_at: null, revoked_at: "2026-01-01" },
      ],
    });
    render(<MemoryRouter initialEntries={["/orgs/o1/keys"]}><Keys /></MemoryRouter>);
    await waitFor(() => expect(screen.getByText("live")).toBeTruthy());
    expect(screen.queryByText("old")).toBeNull();
  });

  it("says why an API key could not be created or revoked", async () => {
    withSession({
      apiKeys: async () => [{ id: "1", name: "live", prefix: "tsp_ab", scopes: [], last_used_at: null, revoked_at: null }],
      createKey: vi.fn().mockRejectedValue(new Error("needs the admin role")),
      revokeKey: vi.fn().mockRejectedValue(new Error("no such key")),
    });
    render(<MemoryRouter initialEntries={["/orgs/o1/keys"]}><Keys /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: "Revoke" }));
    expect((await screen.findByRole("alert")).textContent).toBe("no such key");
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "ci" } });
    fireEvent.click(screen.getByRole("button", { name: "Create key" }));
    await waitFor(() => expect(screen.getByRole("alert").textContent).toBe("needs the admin role"));
    expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe("ci");
  });

  it("opens an invoice's PDF from the signed link the API returns", async () => {
    const invoicePdfUrl = vi.fn().mockResolvedValue("https://files.example/inv-1.pdf?sig=1");
    withSession({
      plans: async () => [],
      billing: async () => ({ plan: null, features: {}, subscription_status: null, valid_until: null, credits: 0 }),
      invoices: async () => [{ id: "i1", number: "INV-1", kind: "tax_invoice", total: 11800, currency: "INR", issued_at: "2026-12-01T00:00:00Z" }],
      invoicePdfUrl,
      billingProfile: async () => null,
    });
    const clicked: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      clicked.push(this.href);
    });
    render(
      <MemoryRouter initialEntries={["/orgs/o1/billing"]}>
        <Routes><Route path="/orgs/:orgId/billing" element={<BillingPage />} /></Routes>
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "PDF" }));
    await waitFor(() => expect(clicked).toEqual(["https://files.example/inv-1.pdf?sig=1"]));
    expect(invoicePdfUrl).toHaveBeenCalledWith("o1", "i1");
  });

  it("says when an invoice's PDF is not ready", async () => {
    withSession({
      plans: async () => [],
      billing: async () => ({ plan: null, features: {}, subscription_status: null, valid_until: null, credits: 0 }),
      invoices: async () => [{ id: "i1", number: "INV-1", kind: "tax_invoice", total: 100, currency: "INR", issued_at: "2026-12-01T00:00:00Z" }],
      invoicePdfUrl: async () => null,
      billingProfile: async () => null,
    });
    render(
      <MemoryRouter initialEntries={["/orgs/o1/billing"]}>
        <Routes><Route path="/orgs/:orgId/billing" element={<BillingPage />} /></Routes>
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "PDF" }));
    expect((await screen.findByRole("status")).textContent).toMatch(/not ready yet/);
  });

  it("loads and saves the billing details, showing the API's error as it comes", async () => {
    const saveBillingProfile = vi
      .fn()
      .mockRejectedValueOnce(new Error("That GSTIN is not valid"))
      .mockResolvedValueOnce({ gstin: "29ABCDE1234F1Z5", state_code: "29" });
    withSession({
      plans: async () => [],
      billing: async () => ({ plan: "free", features: {}, subscription_status: null, valid_until: null, credits: 0 }),
      invoices: async () => [],
      billingProfile: async () => ({ legal_name: "Acme Pvt Ltd", email: "bills@acme.in", address: "1 MG Road, Bengaluru", gstin: null, country: "IN", state_code: null, city: "Bengaluru", pincode: null }),
      saveBillingProfile,
    });
    render(
      <MemoryRouter initialEntries={["/orgs/o1/billing"]}>
        <Routes><Route path="/orgs/:orgId/billing" element={<BillingPage />} /></Routes>
      </MemoryRouter>,
    );
    const name = await screen.findByLabelText("Legal name");
    await waitFor(() => expect((name as HTMLInputElement).value).toBe("Acme Pvt Ltd"));
    fireEvent.change(screen.getByLabelText("GSTIN (optional)"), { target: { value: "29abcde1234f1z5 " } });
    fireEvent.click(screen.getByRole("button", { name: "Save billing details" }));
    expect((await screen.findByRole("status")).textContent).toBe("That GSTIN is not valid");
    fireEvent.click(screen.getByRole("button", { name: "Save billing details" }));
    await waitFor(() => expect(screen.getByRole("status").textContent).toMatch(/saved/));
    expect(saveBillingProfile).toHaveBeenLastCalledWith("o1", {
      legal_name: "Acme Pvt Ltd", email: "bills@acme.in", address: "1 MG Road, Bengaluru", gstin: "29ABCDE1234F1Z5", country: "IN", city: "Bengaluru", pincode: null,
    });
  });

  it("lets a subscription with a failed renewal be cancelled so another plan can be chosen", async () => {
    withSession({
      plans: async () => [],
      billing: async () => ({
        plan: "pro_monthly", features: {}, subscription_status: "pending", valid_until: "2027-01-31T00:00:00Z", credits: 0, cancel_at_period_end: false,
      }),
      invoices: async () => [],
      billingProfile: async () => null,
    });
    render(
      <MemoryRouter initialEntries={["/orgs/o1/billing"]}>
        <Routes><Route path="/orgs/:orgId/billing" element={<BillingPage />} /></Routes>
      </MemoryRouter>,
    );
    expect(await screen.findByRole("button", { name: "Cancel subscription" })).toBeTruthy();
    expect(screen.getByText("To switch to another plan, cancel the current one first.")).toBeTruthy();
  });

  it("cancels a live subscription after a confirm and says when the plan ends", async () => {
    const cancelSubscription = vi.fn().mockResolvedValue({ status: "active", cancel_at_period_end: true });
    let ending = false;
    withSession({
      plans: async () => [],
      billing: async () => ({
        plan: "pro_monthly", features: {}, subscription_status: "active", valid_until: "2027-01-31T00:00:00Z", credits: 0, cancel_at_period_end: ending,
      }),
      invoices: async () => [],
      billingProfile: async () => null,
      cancelSubscription,
    });
    const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
    render(
      <MemoryRouter initialEntries={["/orgs/o1/billing"]}>
        <Routes><Route path="/orgs/:orgId/billing" element={<BillingPage />} /></Routes>
      </MemoryRouter>,
    );
    const button = await screen.findByRole("button", { name: "Cancel subscription" });
    fireEvent.click(button);
    expect(cancelSubscription).not.toHaveBeenCalled();
    ending = true;
    fireEvent.click(button);
    await waitFor(() => expect(cancelSubscription).toHaveBeenCalledWith("o1"));
    expect(confirm).toHaveBeenCalledTimes(2);
    expect((await screen.findByRole("note")).textContent).toMatch(/won't renew/);
    expect(screen.queryByRole("button", { name: "Cancel subscription" })).toBeNull();
  });

  it("keeps billing details and cancelling away from members", async () => {
    withSession(
      {
        plans: async () => [],
        billing: async () => ({ plan: "pro_monthly", features: {}, subscription_status: "active", valid_until: null, credits: 0 }),
        invoices: async () => [],
      },
      [{ id: "o1", name: "Acme", slug: "acme", role: "member" }],
    );
    render(
      <MemoryRouter initialEntries={["/orgs/o1/billing"]}>
        <Routes><Route path="/orgs/:orgId/billing" element={<BillingPage />} /></Routes>
      </MemoryRouter>,
    );
    await screen.findByText("pro_monthly");
    expect(screen.queryByRole("button", { name: "Cancel subscription" })).toBeNull();
    expect(screen.queryByLabelText("Legal name")).toBeNull();
  });

  it("shows the referral link and how many joined with it", async () => {
    withSession({
      consents: async () => ({ up_to_date: true, required: [] }) as never,
      emailPrefs: async () => ({ marketing: false }) as never,
      deletionStatus: async () => ({ pending: false, scheduled_for: null }),
      referral: async () => ({ code: "ABCD2345", referred: 2 }),
    });
    render(<MemoryRouter><Settings /></MemoryRouter>);
    const link = (await screen.findByLabelText("Your referral link")) as HTMLInputElement;
    expect(link.value).toBe(`${window.location.origin}/?ref=ABCD2345`);
    expect(screen.getByText("2 people have joined with it.")).toBeTruthy();
  });
});
