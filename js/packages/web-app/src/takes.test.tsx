import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "./client";
import * as session from "./session";
import { readerMessage, scoreLine, Takes } from "./takes";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

type Handler = (req: Request) => Response | Promise<Response>;
function withSession(handler: Handler, role = "admin") {
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) =>
    handler(input instanceof Request ? input : new Request(input, init)),
  );
  vi.spyOn(session, "useSession").mockReturnValue({
    cfg: {} as never, api: {} as never, client: apiClient(() => "tok", fetcher as typeof fetch),
    reload: async () => {}, signOut: async () => {},
    me: { sub: "me", email: "a@b.c", name: null, organizations: [{ id: "o1", name: "Acme", slug: "acme", role }] },
  });
  return fetcher;
}

const held = {
  id: "t1", item_id: "story-1", side: "for", body: "Great recipe, my kids loved it.",
  reasons: ["relevance is borderline"], scores: { civility: 0.9, relevance: 0.45 },
};
const appeal = {
  id: "t2", item_id: "story-2", side: "against", body: "Only an idiot would bake this.",
  reasons: ["keep it civil"], complaint_id: "c7", reference: "C-2026-000012",
  appeal: "Appeal of submission t2 on item story-2.\nModeration said: keep it civil\nReader says: I was quoting my aunt.",
  appealed_at: "2026-12-10T08:00:00Z",
};

const show = () =>
  render(
    <MemoryRouter initialEntries={["/orgs/o1/takes"]}>
      <Routes>
        <Route path="/orgs/:orgId/takes" element={<Takes />} />
      </Routes>
    </MemoryRouter>,
  );

const path = (req: Request) => new URL(req.url).pathname;
afterEach(() => vi.restoreAllMocks());

describe("readers' takes", () => {
  it("orders scores lowest first and finds the reader's words", () => {
    expect(scoreLine({ civility: 0.9, relevance: 0.45, note: "x" })).toBe("relevance 0.45, civility 0.90");
    expect(readerMessage(appeal.appeal)).toBe("I was quoting my aunt.");
    expect(readerMessage("plain text")).toBe("plain text");
  });

  it("is only for owners and admins", () => {
    const fetcher = withSession(() => json([]), "member");
    show();
    expect(screen.getByText(/Only owners and admins of Acme review readers' takes/)).toBeTruthy();
    expect(fetcher).not.toHaveBeenCalled();
  });

  it("says when takes aren't set up", async () => {
    withSession(() => json({ error: { type: "http_error", message: "Not Found" } }, 404));
    show();
    expect((await screen.findByRole("note")).textContent).toMatch(/aren't set up/);
    expect(screen.queryByText("Held for review")).toBeNull();
  });

  it("accepts a held take and rejects another only with a reason", async () => {
    const calls: { path: string; body: unknown; org: string | null }[] = [];
    let queue = [held, { ...held, id: "t3", body: "Second take" }];
    withSession(async (req) => {
      if (req.method === "GET") return json(path(req).endsWith("/appeals") ? [] : queue);
      const body = (await req.json()) as { accept: boolean };
      calls.push({ path: path(req), body, org: req.headers.get("x-org-id") });
      queue = queue.slice(1);
      return json({ id: "t1", status: body.accept ? "accepted" : "rejected" });
    });
    show();
    expect(await screen.findByText(/Great recipe/)).toBeTruthy();
    expect(screen.getAllByText("Held because: relevance is borderline")).toHaveLength(2);
    expect(screen.getAllByText("Scores: relevance 0.45, civility 0.90")).toHaveLength(2);
    expect(screen.getByText("No open appeals.")).toBeTruthy();
    fireEvent.click(screen.getAllByText("Accept")[0]);
    expect((await screen.findByRole("status")).textContent).toBe("Take accepted and published.");
    await waitFor(() => expect(screen.getAllByText("Accept")).toHaveLength(1));
    const reject = screen.getByText("Reject") as HTMLButtonElement;
    expect(reject.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Reason for the author"), { target: { value: " Off topic for this recipe. " } });
    fireEvent.click(reject);
    expect(await screen.findByText("Nothing is waiting.")).toBeTruthy();
    expect(calls).toEqual([
      { path: "/api/engage/staff/submissions/t1/review", body: { accept: true, note: "" }, org: "o1" },
      { path: "/api/engage/staff/submissions/t3/review", body: { accept: false, note: "Off topic for this recipe." }, org: "o1" },
    ]);
  });

  it("decides an appeal with text for the reader", async () => {
    const bodies: unknown[] = [];
    let open = [appeal];
    withSession(async (req) => {
      if (req.method === "GET") return json(path(req).endsWith("/appeals") ? open : []);
      bodies.push({ path: path(req), body: await req.json() });
      open = [];
      return json({ id: "t2", status: "accepted" });
    });
    show();
    expect(await screen.findByText(/The reader says: I was quoting my aunt\./)).toBeTruthy();
    expect(screen.getByText("Rejected because: keep it civil")).toBeTruthy();
    expect(screen.getByRole("link", { name: "C-2026-000012" }).getAttribute("href")).toBe("/orgs/o1/complaints/c7");
    expect((screen.getByText("Uphold and publish") as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Decision for the reader"), { target: { value: "Context makes it fine." } });
    fireEvent.click(screen.getByText("Uphold and publish"));
    expect((await screen.findByRole("status")).textContent).toMatch(/Appeal upheld/);
    expect(await screen.findByText("No open appeals.")).toBeTruthy();
    expect(bodies).toEqual([
      { path: "/api/engage/staff/submissions/t2/appeal", body: { upheld: true, resolution: "Context makes it fine." } },
    ]);
  });

  it("shows the API's error", async () => {
    withSession((req) =>
      req.method === "GET"
        ? json(path(req).endsWith("/appeals") ? [appeal] : [])
        : json({ error: { type: "submission_rejected", message: "this take has no open appeal" } }, 422),
    );
    show();
    await screen.findByText(/I was quoting/);
    fireEvent.change(screen.getByLabelText("Decision for the reader"), { target: { value: "No." } });
    fireEvent.click(screen.getByText("Keep rejected"));
    expect((await screen.findByRole("alert")).textContent).toBe("this take has no open appeal");
  });
});
