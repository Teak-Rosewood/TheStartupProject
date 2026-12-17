import type { ReactNode } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "./client";
import { DueReviews } from "./lifecycle";
import * as session from "./session";
import { ReviewStory } from "./stories";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

const item = (over: Record<string, unknown> = {}) => ({
  id: "i1", type: "article", slug: "budget-vote", state: "published", lang: "en",
  current_version_id: "v1", published_version_id: "v1", publish_at: null, lifecycle: "open",
  review_due_at: "2020-01-01T00:00:00Z", frozen_at: null, frozen_reason: null, ...over,
});
const version = {
  id: "v1", number: 1, lang: "en", title: "Council passes the budget", author_kind: "human",
  body: [{ type: "paragraph", text: "It passed 7 to 2." }], summary: "", disclosures: [], change_note: "",
  created_by: "ann", created_at: "2026-12-10T09:00:00Z",
};

type Handler = (req: Request) => Response | Promise<Response>;
/** The review screen also loads the story's reader polls; these tests have none. */
const readerPolls =
  (handler: (req: Request) => Response | Promise<Response>) =>
  (req: Request) =>
    new URL(req.url).pathname === "/api/engage/polls" ? json([]) : handler(req);

function withSession(handler: Handler, role = "owner") {
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) =>
    readerPolls(handler)(input instanceof Request ? input : new Request(input, init)),
  );
  vi.spyOn(session, "useSession").mockReturnValue({
    cfg: {} as never, api: {} as never, client: apiClient(() => "tok", fetcher as typeof fetch),
    reload: async () => {}, signOut: async () => {},
    me: { sub: "s", email: "a@b.c", name: null, organizations: [{ id: "o1", name: "Acme", slug: "acme", role }] },
  });
  return fetcher;
}

const at = (path: string, route: string, el: ReactNode) =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path={route} element={el} />
      </Routes>
    </MemoryRouter>,
  );

afterEach(() => vi.restoreAllMocks());

describe("due for review", () => {
  it("lists published stories whose review is due", async () => {
    const asked: string[] = [];
    withSession((req) => {
      asked.push(new URL(req.url).search);
      return json({ items: [{ ...item(), title: "Council passes the budget", updated_at: null }], total: 1 });
    });
    at("/orgs/o1/review-due", "/orgs/:orgId/review-due", <DueReviews />);
    const link = await screen.findByRole("link", { name: "Council passes the budget" });
    expect(link.getAttribute("href")).toBe("/orgs/o1/stories/i1/review");
    expect(asked[0]).toContain("review_due=true");
  });
});

describe("published story actions", () => {
  const route = "/orgs/:orgId/stories/:itemId/review";

  function serve(state: Record<string, unknown>) {
    const sent: unknown[] = [];
    withSession(async (req) => {
      const path = new URL(req.url).pathname;
      if (req.method === "POST") {
        sent.push([path.replace("/api/cms/items/i1/", ""), await req.json()]);
        return json(path.endsWith("/notes") ? { id: "c1", kind: "correction" } : item(state));
      }
      if (path.endsWith("/versions/v1")) return json(version);
      return json({ ...item(state), versions: [] });
    });
    return sent;
  }

  it("keeps a story up to date, and asks why before freezing it", async () => {
    const sent = serve({});
    at("/orgs/o1/stories/i1/review", route, <ReviewStory />);
    expect(await screen.findByText(/review was due/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Freeze" }));
    expect(screen.getByRole("alert").textContent).toMatch(/Say why/);
    fireEvent.click(screen.getByRole("button", { name: "Keep up to date" }));
    await waitFor(() => expect(sent).toEqual([["review", { decision: "living", reason: "" }]]));
    fireEvent.change(screen.getByLabelText("Review note"), { target: { value: "Prices changed since." } });
    fireEvent.click(screen.getByRole("button", { name: "Freeze" }));
    await waitFor(() => expect(sent[1]).toEqual(["review", { decision: "frozen", reason: "Prices changed since." }]));
  });

  it("adds a reader note and unpublishes with a reason", async () => {
    const sent = serve({});
    at("/orgs/o1/stories/i1/review", route, <ReviewStory />);
    fireEvent.change(await screen.findByLabelText("Note for readers"), { target: { value: "The vote was 7 to 2." } });
    fireEvent.click(screen.getByRole("button", { name: "Add note" }));
    await waitFor(() => expect(screen.getByRole("status").textContent).toMatch(/Note added/));
    fireEvent.change(screen.getByLabelText("Why unpublish"), { target: { value: "Legal asked us to." } });
    fireEvent.click(screen.getByRole("button", { name: "Unpublish" }));
    await waitFor(() =>
      expect(sent).toEqual([
        ["notes", { kind: "correction", public_note: "The vote was 7 to 2." }],
        ["unpublish", { reason: "Legal asked us to." }],
      ]),
    );
  });

  it("unfreezes a frozen story", async () => {
    const sent = serve({ lifecycle: "frozen", frozen_at: "2026-12-01T00:00:00Z", frozen_reason: "Out of date" });
    at("/orgs/o1/stories/i1/review", route, <ReviewStory />);
    expect(await screen.findByText(/Out of date/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Freeze" })).toBeNull();
    fireEvent.change(screen.getByLabelText("Why unfreeze"), { target: { value: "Updating it again." } });
    fireEvent.click(screen.getByRole("button", { name: "Unfreeze" }));
    await waitFor(() => expect(sent).toEqual([["unfreeze", { reason: "Updating it again." }]]));
  });

  it("shows members the lifecycle but no actions", async () => {
    withSession((req) => {
      const path = new URL(req.url).pathname;
      if (path.endsWith("/versions/v1")) return json(version);
      return json({ ...item(), versions: [] });
    }, "member");
    at("/orgs/o1/stories/i1/review", route, <ReviewStory />);
    expect(await screen.findByText(/Not reviewed yet/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Unpublish" })).toBeNull();
  });
});
