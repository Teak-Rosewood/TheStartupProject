import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { UserManager } from "oidc-client-ts";
import { afterEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "./client";
import { CompanySignIn } from "./companySignIn";
import { SessionProvider } from "./session";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

const fakeAuth = (user: unknown = null) => {
  const signinRedirect = vi.fn(async () => undefined);
  const removeUser = vi.fn(async () => undefined);
  const auth = { getUser: async () => user, removeUser, signinRedirect } as unknown as UserManager;
  return { auth, signinRedirect, removeUser };
};

const lookups = (answer: (email: string) => Response) => {
  const seen: string[] = [];
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = input instanceof Request ? input : new Request(input, init);
    const url = new URL(req.url);
    seen.push(url.pathname);
    return answer(url.searchParams.get("email") ?? "");
  });
  return { fetcher: fetcher as unknown as typeof fetch, seen };
};

const typeAndGo = (email: string) => {
  fireEvent.change(screen.getByLabelText("Work email"), { target: { value: email } });
  fireEvent.click(screen.getByRole("button", { name: "Continue" }));
};

afterEach(() => vi.restoreAllMocks());

describe("company sign-in", () => {
  it("sends an address with a provider straight to it", async () => {
    const { auth, signinRedirect } = fakeAuth();
    const { fetcher, seen } = lookups((email) =>
      json({ provider: email.endsWith("@acme.test") ? "sso-o1" : null, required: true }),
    );
    render(<CompanySignIn auth={auth} client={apiClient(() => undefined, fetcher)} />);
    typeAndGo("ana@acme.test");
    await waitFor(() => expect(signinRedirect).toHaveBeenCalled());
    expect(seen).toEqual(["/api/public/sso/route"]);
    expect(signinRedirect).toHaveBeenCalledWith({ state: "/", extraQueryParams: { identity_provider: "sso-o1" } });
  });

  it("offers the usual sign-in when the company has none", async () => {
    const { auth, signinRedirect } = fakeAuth();
    const { fetcher } = lookups(() => json({ provider: null, required: false }));
    render(<CompanySignIn auth={auth} client={apiClient(() => undefined, fetcher)} />);
    typeAndGo("ana@gmail.test");
    fireEvent.click(await screen.findByRole("button", { name: "Use the usual sign-in" }));
    expect(signinRedirect).toHaveBeenCalledWith({ state: "/" });
  });

  it("says so when lookups are rate limited", async () => {
    const { auth, signinRedirect } = fakeAuth();
    const { fetcher } = lookups(() => json({ error: { type: "rate_limited", message: "too many lookups, try again soon" } }, 429));
    render(<CompanySignIn auth={auth} client={apiClient(() => undefined, fetcher)} />);
    typeAndGo("ana@acme.test");
    expect((await screen.findByRole("alert")).textContent).toContain("too many lookups");
    expect(signinRedirect).not.toHaveBeenCalled();
  });

  it("sends someone who must use their company's sign-in back through it", async () => {
    const user = { expired: false, id_token: "id", access_token: "a", profile: { email: "ana@acme.test" } };
    const { auth, signinRedirect, removeUser } = fakeAuth(user);
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init);
      const url = new URL(req.url);
      if (url.pathname === "/api/public/sso/route") return json({ provider: "sso-o1", required: true });
      return json({ error: { type: "sso_required", message: "this organization requires signing in through its identity provider" } }, 403);
    });
    render(
      <SessionProvider cfg={{ issuer: "i", clientId: "c", hostedLoginUrl: "h", razorpayScript: "r" } as never} auth={auth}>
        <p>signed in</p>
      </SessionProvider>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Sign in with your company" }));
    await waitFor(() => expect(signinRedirect).toHaveBeenCalled());
    expect(removeUser).toHaveBeenCalled();
    expect(signinRedirect).toHaveBeenCalledWith({ state: "/", extraQueryParams: { identity_provider: "sso-o1" } });
    expect(screen.queryByText("signed in")).toBeNull();
  });
});
