import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "./client";
import { AcceptInvite, inviteLink, Members, roleChoices } from "./members";
import * as session from "./session";
import { returnPath } from "./session";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

type Handler = (req: Request) => Response | Promise<Response>;
function withSession(handler: Handler, role = "admin", reload = async () => {}) {
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) =>
    handler(input instanceof Request ? input : new Request(input, init)),
  );
  vi.spyOn(session, "useSession").mockReturnValue({
    cfg: {} as never, api: {} as never, client: apiClient(() => "tok", fetcher as typeof fetch),
    reload, signOut: async () => {},
    me: { sub: "me", email: "a@b.c", name: null, organizations: [{ id: "o1", name: "Acme", slug: "acme", role }] },
  });
  return fetcher;
}

const people = [
  { sub: "me", role: "admin", email: "a@b.c", name: null },
  { sub: "own", role: "owner", email: "owner@b.c", name: "Olu" },
  { sub: "m2", role: "member", email: "m2@b.c", name: null },
];

afterEach(() => vi.restoreAllMocks());

const path = (req: Request) => new URL(req.url).pathname;

const at = (path: string, el: React.ReactNode, route: string) =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path={route} element={el} />
        <Route path="/orgs/:orgId" element={<p>Org page</p>} />
        <Route path="/" element={<p>Home</p>} />
      </Routes>
    </MemoryRouter>,
  );

describe("members", () => {
  it("lists members and invites someone, showing the link once", async () => {
    const bodies: unknown[] = [];
    withSession(async (req) => {
      if (req.method === "GET") return json(path(req).endsWith("/invites") ? [] : people);
      bodies.push(await req.json());
      return json({ id: "i1", email: "new@b.c", role: "admin", expires_at: "2026-12-23T00:00:00Z", token: "t/ok+en" }, 201);
    });
    at("/orgs/o1/members", <Members />, "/orgs/:orgId/members");
    expect(await screen.findByText(/owner@b\.c/)).toBeTruthy();
    // owners and yourself have no Remove button
    expect(screen.getAllByText("Remove")).toHaveLength(1);
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: " new@b.c " } });
    fireEvent.change(screen.getByLabelText("Role"), { target: { value: "admin" } });
    fireEvent.click(screen.getByText("Send invite"));
    const link = (await screen.findByLabelText("Invite link")) as HTMLInputElement;
    expect(link.value).toBe(`${window.location.origin}/app/invite?token=t%2Fok%2Ben`);
    expect(bodies).toEqual([{ email: "new@b.c", role: "admin" }]);
  });

  it("hides invite and remove from members", async () => {
    withSession(() => json(people), "member");
    at("/orgs/o1/members", <Members />, "/orgs/:orgId/members");
    expect(await screen.findByText(/m2@b\.c/)).toBeTruthy();
    expect(screen.queryByText("Send invite")).toBeNull();
    expect(screen.queryByText("Remove")).toBeNull();
  });

  it("removes a member after confirming", async () => {
    let list = people;
    const fetcher = withSession((req) => {
      if (req.method === "DELETE") {
        expect(new URL(req.url).pathname).toBe("/api/orgs/o1/members/m2");
        list = people.slice(0, 2);
        return new Response(null, { status: 204 });
      }
      return json(path(req).endsWith("/invites") ? [] : list);
    });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    at("/orgs/o1/members", <Members />, "/orgs/:orgId/members");
    fireEvent.click(await screen.findByText("Remove"));
    await waitFor(() => expect(screen.queryByText(/m2@b\.c/)).toBeNull());
    expect(fetcher.mock.calls.filter(([r]) => (r as Request).method === "DELETE")).toHaveLength(1);
  });

  it("lists invites waiting to join and revokes one after confirming", async () => {
    let invites = [
      { id: "i1", email: "new@b.c", role: "member", created_at: "2026-12-16T00:00:00Z", expires_at: "2026-12-23T00:00:00Z" },
    ];
    const revoked: string[] = [];
    withSession((req) => {
      if (req.method === "DELETE") {
        revoked.push(path(req));
        invites = [];
        return new Response(null, { status: 204 });
      }
      return json(path(req).endsWith("/invites") ? invites : people);
    });
    vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
    at("/orgs/o1/members", <Members />, "/orgs/:orgId/members");
    expect(await screen.findByText("Waiting to join")).toBeTruthy();
    fireEvent.click(screen.getByText("Revoke"));
    expect(revoked).toEqual([]);
    fireEvent.click(screen.getByText("Revoke"));
    await waitFor(() => expect(screen.queryByText("Waiting to join")).toBeNull());
    expect(revoked).toEqual(["/api/orgs/o1/invites/i1"]);
  });

  it("changes a member's role, and shows the API's refusal", async () => {
    const sent: unknown[] = [];
    withSession(async (req) => {
      if (req.method === "PATCH") {
        sent.push([path(req), await req.json()]);
        return sent.length === 1 ? json({ sub: "m2", role: "admin" }) : json({ error: { message: "only an owner can change owners" } }, 403);
      }
      return json(path(req).endsWith("/invites") ? [] : people);
    });
    at("/orgs/o1/members", <Members />, "/orgs/:orgId/members");
    const picker = (await screen.findByLabelText("Role for m2@b.c")) as HTMLSelectElement;
    // an admin can't touch an owner's row or pick owner
    expect(screen.queryByLabelText("Role for owner@b.c")).toBeNull();
    expect([...picker.options].map((o) => o.value)).toEqual(["admin", "member"]);
    fireEvent.change(picker, { target: { value: "admin" } });
    await waitFor(() => expect(sent).toEqual([["/api/orgs/o1/members/m2", { role: "admin" }]]));
    // the list reloads as it stands on the server; a refused change says why and keeps the old role
    await waitFor(() => expect(picker.value).toBe("member"));
    fireEvent.change(picker, { target: { value: "admin" } });
    expect((await screen.findByRole("alert")).textContent).toMatch(/only an owner/);
    expect(picker.value).toBe("member");
  });

  it("offers owners every role and members none", () => {
    expect(roleChoices("owner", "owner")).toEqual(["owner", "admin", "member"]);
    expect(roleChoices("admin", "owner")).toEqual([]);
    expect(roleChoices("admin", "member")).toEqual(["admin", "member"]);
    expect(roleChoices("member", "member")).toEqual([]);
  });
});

describe("accepting an invite", () => {
  it("accepts once, reloads the account and opens the organization", async () => {
    const reload = vi.fn(async () => {});
    const fetcher = withSession(async (req) => {
      expect(await req.json()).toEqual({ token: "tok123" });
      return json({ org_id: "o9", role: "member" });
    }, "member", reload);
    at("/invite?token=tok123", <AcceptInvite />, "/invite");
    expect(await screen.findByText("Org page")).toBeTruthy();
    expect(reload).toHaveBeenCalledOnce();
    expect(fetcher).toHaveBeenCalledOnce();
  });

  it("explains a refused or incomplete link", async () => {
    withSession(() => json({ type: "invalid_invite", message: "invite expired" }, 400));
    at("/invite?token=old", <AcceptInvite />, "/invite");
    expect(await screen.findByText(/couldn't accept this invite/)).toBeTruthy();
    vi.restoreAllMocks();
    withSession(() => json({}));
    at("/invite", <AcceptInvite />, "/invite");
    expect(screen.getByText(/link is incomplete/)).toBeTruthy();
  });

  it("keeps the token through sign-in", () => {
    expect(returnPath({ pathname: "/app/invite", search: "?token=abc" })).toBe("/invite?token=abc");
    expect(returnPath({ pathname: "/app", search: "" })).toBe("/");
    expect(inviteLink("https://x.test", "a b")).toBe("https://x.test/app/invite?token=a%20b");
  });
});
