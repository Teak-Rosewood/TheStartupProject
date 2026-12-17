import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "./client";
import { noticeLink, Notifications } from "./notifications";
import * as session from "./session";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

const notice = (over: Record<string, unknown>) => ({
  id: 1, kind: "ai.credits", title: "Your AI credits are running low", body: "96 credits are left.",
  url: "/app/orgs/o1/billing", created_at: "2026-12-16T09:00:00Z", read: false, ...over,
});

function withSession(handler: (req: Request) => Response | Promise<Response>) {
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) =>
    handler(input instanceof Request ? input : new Request(input, init)),
  );
  vi.spyOn(session, "useSession").mockReturnValue({
    cfg: {} as never, api: {} as never, client: apiClient(() => "tok", fetcher as typeof fetch),
    reload: async () => {}, signOut: async () => {},
    me: { sub: "s", email: "a@b.c", name: null, organizations: [] },
  });
  return fetcher;
}

afterEach(() => vi.restoreAllMocks());

describe("notifications", () => {
  it("links into the app in place, https normally, and nothing else", () => {
    expect(noticeLink("/app/orgs/o1/billing")).toEqual({ inApp: "/orgs/o1/billing" });
    expect(noticeLink("https://news.example/story")).toEqual({ href: "https://news.example/story" });
    expect(noticeLink("javascript:alert(1)")).toBeNull();
    expect(noticeLink("/elsewhere")).toBeNull();
    expect(noticeLink(null)).toBeNull();
  });

  it("shows the unread count, opens the list, follows a notice and marks all read", async () => {
    let unread = 2;
    const marked: unknown[] = [];
    withSession(async (req) => {
      if (req.method === "POST") {
        marked.push(await req.json());
        unread = 0;
        return json({ marked: 2 });
      }
      return json({
        unread,
        items: [
          notice({ read: unread === 0 }),
          notice({ id: 2, kind: "webhooks.disabled", title: "A webhook endpoint was turned off", url: null, read: unread === 0 }),
        ],
      });
    });
    render(
      <MemoryRouter initialEntries={["/"]}>
        <Notifications />
        <Routes>
          <Route path="/" element={<p>Home</p>} />
          <Route path="/orgs/:orgId/billing" element={<p>Billing page</p>} />
        </Routes>
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByText("Notifications (2)"));
    expect(await screen.findByText("A webhook endpoint was turned off")).toBeTruthy();
    fireEvent.click(screen.getByText("Mark all as read"));
    await waitFor(() => expect(screen.getByText("Notifications")).toBeTruthy());
    expect(marked).toEqual([{}]);
    fireEvent.click(screen.getByRole("link", { name: "Your AI credits are running low" }));
    expect(await screen.findByText("Billing page")).toBeTruthy();
  });

  it("stays out of the way when notifications can't be read", async () => {
    const fetcher = withSession(() => json({ type: "not_found", message: "no" }, 404));
    const { container } = render(
      <MemoryRouter>
        <Notifications />
      </MemoryRouter>,
    );
    await waitFor(() => expect(fetcher).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 10));
    expect(container.textContent).toBe("");
  });
});
