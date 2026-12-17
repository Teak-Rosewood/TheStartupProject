import type { ReactNode } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "./client";
import * as session from "./session";
import { ReviewQueue, ReviewStory, Stories } from "./stories";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

const item = (over: Record<string, unknown> = {}) => ({
  id: "i1", type: "article", slug: "budget-vote", state: "in_review", lang: "en",
  current_version_id: "v1", published_version_id: null, publish_at: null, lifecycle: "open",
  review_due_at: null, frozen_at: null, frozen_reason: null, ...over,
});
const summary = (over: Record<string, unknown> = {}) => ({
  ...item(), title: "Council passes the budget", updated_at: "2026-12-10T09:00:00Z", ...over,
});
const version = {
  id: "v1", number: 1, lang: "en", title: "Council passes the budget", author_kind: "human",
  body: [{ type: "heading", text: "The vote" }, { type: "paragraph", text: "It passed 7 to 2." }],
  summary: "A short summary.", disclosures: [], change_note: "", created_by: "ann",
  created_at: "2026-12-10T09:00:00Z",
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

describe("stories list", () => {
  it("lists the organization's stories with its org header and pages through them", async () => {
    const seen: Request[] = [];
    withSession((req) => {
      seen.push(req);
      const offset = Number(new URL(req.url).searchParams.get("offset"));
      return json({ items: [summary({ id: offset ? "i2" : "i1", title: offset ? "Second" : "First" })], total: 26 });
    });
    at("/orgs/o1/stories", "/orgs/:orgId/stories", <Stories />);
    await waitFor(() => expect(screen.getByRole("link", { name: "First" })).toBeTruthy());
    expect(screen.getByRole("link", { name: "First" }).getAttribute("href")).toBe("/orgs/o1/stories/i1");
    const first = seen[0];
    expect(new URL(first.url).pathname).toBe("/api/cms/items");
    expect(first.headers.get("x-org-id")).toBe("o1");
    expect(first.headers.get("authorization")).toBe("Bearer tok");
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => expect(screen.getByRole("link", { name: "Second" })).toBeTruthy());
    expect(new URL(seen.at(-1)!.url).searchParams.get("offset")).toBe("25");
  });

  it("filters by state", async () => {
    const seen: URL[] = [];
    withSession((req) => {
      seen.push(new URL(req.url));
      return json({ items: [], total: 0 });
    });
    at("/orgs/o1/stories", "/orgs/:orgId/stories", <Stories />);
    await waitFor(() => expect(screen.getByText("No stories here yet.")).toBeTruthy());
    fireEvent.click(screen.getByRole("button", { name: "Published" }));
    await waitFor(() => expect(seen.at(-1)!.searchParams.getAll("state")).toEqual(["published"]));
  });

  it("shows the review queue", async () => {
    const seen: URL[] = [];
    withSession((req) => {
      seen.push(new URL(req.url));
      return json({ items: [summary()], total: 1 });
    }, "member");
    at("/orgs/o1/review", "/orgs/:orgId/review", <ReviewQueue />);
    await waitFor(() => expect(screen.getByRole("link", { name: "Council passes the budget" })).toBeTruthy());
    expect(seen[0].searchParams.getAll("state")).toEqual(["in_review"]);
    expect(screen.getByText(/Only owners and admins/)).toBeTruthy();
  });
});

describe("review screen", () => {
  const route = "/orgs/:orgId/stories/:itemId/review";

  it("shows the current version and approves it", async () => {
    let state = "in_review";
    const posts: string[] = [];
    withSession((req) => {
      const path = new URL(req.url).pathname;
      if (req.method === "POST") {
        posts.push(path);
        state = "approved";
        return json(item({ state }));
      }
      if (path.endsWith("/versions/v1")) return json(version);
      return json({ ...item({ state }), versions: [{ id: "v1", number: 1, lang: "en", title: version.title, author_kind: "human" }] });
    });
    at("/orgs/o1/stories/i1/review", route, <ReviewStory />);
    await waitFor(() => expect(screen.getByRole("heading", { name: "Council passes the budget", level: 1 })).toBeTruthy());
    expect(screen.getByRole("heading", { name: "The vote" })).toBeTruthy();
    expect(screen.getByText("It passed 7 to 2.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Publish now" })).toBeTruthy());
    expect(posts).toEqual(["/api/cms/items/i1/approve"]);
  });

  it("sends a story back with a reason", async () => {
    const bodies: unknown[] = [];
    withSession(async (req) => {
      const path = new URL(req.url).pathname;
      if (req.method === "POST") {
        bodies.push([path, await req.json()]);
        return json(item({ state: "draft" }));
      }
      if (path.endsWith("/versions/v1")) return json(version);
      return json({ ...item(), versions: [] });
    });
    at("/orgs/o1/stories/i1/review", route, <ReviewStory />);
    const box = await screen.findByLabelText("What needs changing");
    fireEvent.change(box, { target: { value: "Add the vote count by party." } });
    fireEvent.click(screen.getByRole("button", { name: "Request changes" }));
    await waitFor(() =>
      expect(bodies).toEqual([["/api/cms/items/i1/request-changes", { reason: "Add the vote count by party." }]]),
    );
  });

  it("lists the checks that block a publish", async () => {
    withSession((req) => {
      const path = new URL(req.url).pathname;
      if (req.method === "POST")
        return json(
          { error: { type: "http_error", message: "publishing is blocked", request_id: "r1", failed: [{ check: "required_fields", details: { missing: ["title"] } }] } },
          409,
        );
      if (path.endsWith("/versions/v1")) return json(version);
      return json({ ...item({ state: "approved" }), versions: [] });
    });
    at("/orgs/o1/stories/i1/review", route, <ReviewStory />);
    fireEvent.click(await screen.findByRole("button", { name: "Publish now" }));
    await waitFor(() => expect(screen.getByText(/Publishing is blocked by/)).toBeTruthy());
    expect(screen.getByText(/required_fields/)).toBeTruthy();
  });

  it("asks for a reader note when republishing", async () => {
    const bodies: unknown[] = [];
    withSession(async (req) => {
      const path = new URL(req.url).pathname;
      if (req.method === "POST") {
        bodies.push(await req.json());
        return json(item({ state: "published", published_version_id: "v1" }));
      }
      if (path.endsWith("/versions/v1")) return json(version);
      return json({ ...item({ state: "approved", published_version_id: "v0" }), versions: [] });
    });
    at("/orgs/o1/stories/i1/review", route, <ReviewStory />);
    fireEvent.change(await screen.findByLabelText("Note for readers"), { target: { value: "Fixed the vote count." } });
    fireEvent.click(screen.getByRole("button", { name: "Publish now" }));
    await waitFor(() => expect(bodies).toEqual([{ kind: "correction", public_note: "Fixed the vote count." }]));
  });

  it("hides reviewer actions from members", async () => {
    withSession((req) => {
      const path = new URL(req.url).pathname;
      if (path.endsWith("/versions/v1")) return json(version);
      return json({ ...item(), versions: [] });
    }, "member");
    at("/orgs/o1/stories/i1/review", route, <ReviewStory />);
    await screen.findByText("It passed 7 to 2.");
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
  });
});

describe("scheduling", () => {
  const route = "/orgs/:orgId/stories/:itemId/review";

  it("schedules an approved story for a time in the future", async () => {
    const sent: unknown[] = [];
    let state = "approved";
    withSession(async (req) => {
      const path = new URL(req.url).pathname;
      if (req.method === "POST") {
        sent.push([path, await req.json()]);
        state = "scheduled";
        return json(item({ state, publish_at: "2030-01-02T03:04:00Z" }));
      }
      if (path.endsWith("/versions/v1")) return json(version);
      return json({ ...item({ state, publish_at: state === "scheduled" ? "2030-01-02T03:04:00Z" : null }), versions: [] });
    });
    at("/orgs/o1/stories/i1/review", route, <ReviewStory />);
    fireEvent.click(await screen.findByRole("button", { name: "Schedule" }));
    expect(screen.getByRole("alert").textContent).toMatch(/Pick a date and time/);
    fireEvent.change(screen.getByLabelText("Publish at"), { target: { value: "2000-01-01T09:00" } });
    fireEvent.click(screen.getByRole("button", { name: "Schedule" }));
    expect(screen.getByRole("alert").textContent).toMatch(/in the future/);
    fireEvent.change(screen.getByLabelText("Publish at"), { target: { value: "2030-01-02T09:00" } });
    fireEvent.click(screen.getByRole("button", { name: "Schedule" }));
    await waitFor(() => expect(screen.getByText(/Scheduled to publish/)).toBeTruthy());
    expect(sent).toEqual([["/api/cms/items/i1/schedule", { at: new Date("2030-01-02T09:00").toISOString() }]]);
  });

  it("asks for the reader note before scheduling a republish", async () => {
    const sent: unknown[] = [];
    withSession(async (req) => {
      const path = new URL(req.url).pathname;
      if (req.method === "POST") {
        sent.push(await req.json());
        return json(item({ state: "scheduled", publish_at: "2030-01-02T03:04:00Z", published_version_id: "v0" }));
      }
      if (path.endsWith("/versions/v1")) return json(version);
      return json({ ...item({ state: "approved", published_version_id: "v0" }), versions: [] });
    });
    at("/orgs/o1/stories/i1/review", route, <ReviewStory />);
    fireEvent.change(await screen.findByLabelText("Publish at"), { target: { value: "2030-01-02T09:00" } });
    fireEvent.click(screen.getByRole("button", { name: "Schedule" }));
    expect(screen.getByRole("alert").textContent).toMatch(/note for readers/);
    fireEvent.change(screen.getByLabelText("Note for readers"), { target: { value: "Updated the totals." } });
    fireEvent.click(screen.getByRole("button", { name: "Schedule" }));
    await waitFor(() =>
      expect(sent).toEqual([
        { at: new Date("2030-01-02T09:00").toISOString(), kind: "correction", public_note: "Updated the totals." },
      ]),
    );
  });

  it("cancels a schedule or publishes a scheduled story now", async () => {
    const posts: string[] = [];
    withSession((req) => {
      const path = new URL(req.url).pathname;
      if (req.method === "POST") {
        posts.push(path);
        return json(item({ state: "scheduled", publish_at: "2030-01-02T03:04:00Z" }));
      }
      if (path.endsWith("/versions/v1")) return json(version);
      return json({ ...item({ state: "scheduled", publish_at: "2030-01-02T03:04:00Z" }), versions: [] });
    });
    at("/orgs/o1/stories/i1/review", route, <ReviewStory />);
    expect(await screen.findByText(/Scheduled to publish/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Cancel schedule" }));
    await waitFor(() => expect(posts).toEqual(["/api/cms/items/i1/unschedule"]));
    fireEvent.click(screen.getByRole("button", { name: "Publish now" }));
    await waitFor(() => expect(posts).toEqual(["/api/cms/items/i1/unschedule", "/api/cms/items/i1/publish"]));
  });
});
