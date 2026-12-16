import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { AccountApi } from "./account";
import { BillingPage, Keys, Orgs } from "./pages";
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

  it("opens an invoice's PDF from the signed link the API returns", async () => {
    const invoicePdfUrl = vi.fn().mockResolvedValue("https://files.example/inv-1.pdf?sig=1");
    withSession({
      plans: async () => [],
      billing: async () => ({ plan: null, features: {}, subscription_status: null, valid_until: null, credits: 0 }),
      invoices: async () => [{ id: "i1", number: "INV-1", kind: "tax_invoice", total: 11800, currency: "INR", issued_at: "2026-12-01T00:00:00Z" }],
      invoicePdfUrl,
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
    });
    render(
      <MemoryRouter initialEntries={["/orgs/o1/billing"]}>
        <Routes><Route path="/orgs/:orgId/billing" element={<BillingPage />} /></Routes>
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "PDF" }));
    expect((await screen.findByRole("status")).textContent).toMatch(/not ready yet/);
  });
});
