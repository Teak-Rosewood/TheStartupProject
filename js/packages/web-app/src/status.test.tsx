import { render, screen } from "@testing-library/react";
import type { UserManager } from "oidc-client-ts";
import { afterEach, describe, expect, it, vi } from "vitest";
import { loadConfig, statusUrl, type AppConfig } from "./config";
import { SessionProvider } from "./session";
import { StatusLink } from "./status";

const base = {
  issuer: "https://cognito-idp.ap-south-1.amazonaws.com/ap-south-1_abc",
  clientId: "client",
  hostedLoginUrl: "https://login.example.com",
  razorpayScript: "https://checkout.razorpay.com/v1/checkout.js",
};
const fetcherFor = (body: unknown) =>
  vi.fn(async () => new Response(JSON.stringify(body), { status: 200 })) as unknown as typeof fetch;

afterEach(() => vi.restoreAllMocks());

describe("status page link", () => {
  it("keeps an https status page address from config.json", async () => {
    const cfg = await loadConfig(fetcherFor({ ...base, statusUrl: "https://status.example.com" }));
    expect(cfg.statusUrl).toBe("https://status.example.com");
  });

  it("drops a missing, plain http or unsafe address", async () => {
    expect((await loadConfig(fetcherFor(base))).statusUrl).toBeUndefined();
    for (const bad of ["http://status.example.com", "javascript:alert(1)", "status.example.com", 42, ""]) {
      expect(statusUrl(bad)).toBeUndefined();
    }
  });

  it("opens in a new tab, or renders nothing without an address", () => {
    const { container, rerender } = render(<StatusLink />);
    expect(container.textContent).toBe("");
    rerender(<StatusLink url="https://status.example.com" />);
    const link = screen.getByRole("link", { name: "Status" });
    expect(link.getAttribute("href")).toBe("https://status.example.com");
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
  });

  it("points to the status page when the account can't load", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(
      async () =>
        new Response(JSON.stringify({ error: { type: "internal_error", message: "down" } }), {
          status: 500,
          headers: { "content-type": "application/json" },
        }),
    );
    const auth = {
      getUser: async () => ({ expired: false, id_token: "id", access_token: "a" }),
      removeUser: async () => undefined,
      signinRedirect: async () => undefined,
    } as unknown as UserManager;
    const cfg: AppConfig = { ...base, statusUrl: "https://status.example.com" };
    render(
      <SessionProvider cfg={cfg} auth={auth}>
        <p>signed in</p>
      </SessionProvider>,
    );
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Could not load your account");
    expect(screen.getByRole("link", { name: "status page" }).getAttribute("href")).toBe(
      "https://status.example.com",
    );
  });
});
