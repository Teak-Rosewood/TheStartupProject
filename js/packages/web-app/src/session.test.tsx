import { render, screen, waitFor } from "@testing-library/react";
import type { UserManager } from "oidc-client-ts";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AppConfig } from "./config";
import { SessionProvider, useSession } from "./session";

const cfg: AppConfig = {
  issuer: "https://cognito-idp.ap-south-1.amazonaws.com/ap-south-1_abc",
  clientId: "client",
  hostedLoginUrl: "https://login.example.com",
  razorpayScript: "https://checkout.razorpay.com/v1/checkout.js",
};
const tokens = (id: string, expiresIn: number) => ({
  id_token: id, access_token: "a", refresh_token: "r", expires_in: expiresIn, expired: expiresIn <= 0, profile: {},
});

/** An API that records the bearer each call carried. */
function stubApi() {
  const seen: string[] = [];
  vi.stubGlobal("fetch", async (req: Request) => {
    seen.push(req.headers.get("authorization") ?? "");
    return new Response(JSON.stringify({ sub: "s", email: "a@b.c", organizations: [], language: "en" }), {
      headers: { "content-type": "application/json" },
    });
  });
  return seen;
}

function Again() {
  const { api } = useSession();
  return <button onClick={() => void api.me()}>again</button>;
}

/** A sign-in whose stored tokens the test can age. */
function fakeAuth(stored: ReturnType<typeof tokens>) {
  const state = { stored };
  const signinSilent = vi.fn(async () => (state.stored = tokens(`renewed-${signinSilent.mock.calls.length}`, 3600)));
  const signinRedirect = vi.fn(async () => undefined);
  const auth = { getUser: async () => state.stored, signinSilent, signinRedirect, removeUser: vi.fn() };
  return { state, signinSilent, signinRedirect, auth: auth as unknown as UserManager };
}

const show = (auth: UserManager) =>
  render(
    <SessionProvider cfg={cfg} auth={auth}>
      <Again />
    </SessionProvider>,
  );

afterEach(() => vi.unstubAllGlobals());

describe("session", () => {
  it("lets someone sign out when their account cannot be loaded", async () => {
    vi.stubGlobal("fetch", async () =>
      new Response(JSON.stringify({ detail: { type: "account_disabled", message: "account disabled" } }), {
        status: 403, headers: { "content-type": "application/json" },
      }),
    );
    show(fakeAuth(tokens("t", 3600)).auth);
    expect(await screen.findByRole("button", { name: "Sign out" })).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toContain("account disabled");
  });

  it("offers to cancel a scheduled deletion instead of only failing to load", async () => {
    let cancelled = false;
    vi.stubGlobal("fetch", async (req: Request) => {
      const path = new URL(req.url).pathname;
      const json = (body: unknown, status = 200) =>
        new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
      if (path === "/api/me/delete/cancel") {
        cancelled = true;
        return json({ cancelled: true });
      }
      if (path === "/api/me/delete") return json({ pending: !cancelled, scheduled_for: "2027-01-30T00:00:00Z" });
      if (!cancelled) return json({ detail: { type: "account_pending_deletion", message: "scheduled" } }, 403);
      return json({ sub: "s", email: "a@b.c", organizations: [], language: "en" });
    });
    show(fakeAuth(tokens("t", 3600)).auth);
    const keep = await screen.findByRole("button", { name: "Cancel deletion" });
    expect(screen.getByRole("alert").textContent).toContain("2027");
    keep.click();
    await screen.findByRole("button", { name: "again" });
    expect(cancelled).toBe(true);
  });

  it("renews an hour-old sign-in instead of sending the person to sign in again", async () => {
    const seen = stubApi();
    const { auth, signinRedirect } = fakeAuth(tokens("old", -5));
    show(auth);
    await screen.findByRole("button", { name: "again" });
    expect(seen[0]).toBe("Bearer renewed-1");
    expect(signinRedirect).not.toHaveBeenCalled();
  });

  it("renews the token between calls once it runs out, without losing the page", async () => {
    const seen = stubApi();
    const { auth, state, signinSilent } = fakeAuth(tokens("first", 3600));
    show(auth);
    const again = await screen.findByRole("button", { name: "again" });
    expect(signinSilent).not.toHaveBeenCalled();
    state.stored = tokens("first", 10); // about to run out
    again.click();
    again.click();
    await waitFor(() => expect(seen).toHaveLength(3));
    expect(seen.slice(1)).toEqual(["Bearer renewed-1", "Bearer renewed-1"]);
    expect(signinSilent).toHaveBeenCalledTimes(1);
  });

  it("asks the person to sign in when the sign-in can no longer be renewed", async () => {
    stubApi();
    const { auth, signinSilent, signinRedirect } = fakeAuth(tokens("old", -5));
    signinSilent.mockRejectedValue(new Error("invalid_grant"));
    show(auth);
    await waitFor(() => expect(signinRedirect).toHaveBeenCalled());
  });
});
