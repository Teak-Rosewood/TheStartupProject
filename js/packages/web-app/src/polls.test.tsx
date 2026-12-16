import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "./client";
import { buildAxes, describeAxis, describeResults, ReaderPolls } from "./polls";
import * as session from "./session";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

function withSession(handler: (req: Request) => Response | Promise<Response>) {
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) =>
    handler(input instanceof Request ? input : new Request(input, init)),
  );
  vi.spyOn(session, "useSession").mockReturnValue({
    cfg: {} as never, api: {} as never, client: apiClient(() => "tok", fetcher as typeof fetch),
    reload: async () => {}, signOut: async () => {},
    me: { sub: "me", email: "a@b.c", name: null, organizations: [{ id: "o1", name: "Acme", slug: "acme", role: "member" }] },
  });
}

const poll = (id: string, over: Record<string, unknown> = {}) => ({
  id, kind: "scale1d", axes: { x: { label: "Should the council raise fares?", min: 0, max: 10, min_label: "no", max_label: "yes" } },
  opens_at: null, closes_at: null, shift: null, mine: {}, ...over,
});
const few = { n_before: 4, n_after: 2, before: null, after: null, mean_shift: null, min_k: 20 };
const many = { n_before: 40, n_after: 31, before: [], after: [], mean_shift: { n: 30, dx: 1.25, dy: null }, min_k: 20 };

afterEach(() => vi.restoreAllMocks());

describe("reader polls", () => {
  it("builds axes and describes them", () => {
    const x = { label: " Support ", min: "0", max: "10", minLabel: " against ", maxLabel: "" };
    expect(buildAxes(x, null, true)).toEqual({ x: { label: "Support", min: 0, max: 10, min_label: "against" } });
    expect(buildAxes(x, { label: "Sure?", min: "1", max: "5", minLabel: "", maxLabel: "" }, false)).toEqual({
      x: { label: "Support", min: 0, max: 10, min_label: "against" },
      y: { label: "Sure?", min: 1, max: 5 },
      before_required: false,
    });
    expect(describeAxis({ label: "Support", min: 0, max: 10, max_label: "for" })).toBe("Support, 0 to 10 (for)");
    expect(describeResults(few)).toBe("4 answered before reading, 2 after. Results show once 20 readers have answered both.");
    expect(describeResults(many)).toBe("40 answered before reading, 31 after. On average the 30 who answered both moved +1.25.");
  });

  it("lists a story's polls with their results", async () => {
    const asked: string[] = [];
    withSession((req) => {
      const url = new URL(req.url);
      if (url.pathname === "/api/engage/polls") {
        asked.push(url.search);
        return json([poll("p1"), poll("p2", { closes_at: "2026-12-20T10:00:00Z" })]);
      }
      return json(url.pathname.includes("/p1/") ? few : many);
    });
    render(<ReaderPolls orgId="o1" itemId="i1" />);
    expect(await screen.findByText(/Results show once 20 readers/)).toBeTruthy();
    expect(await screen.findByText(/moved \+1\.25/)).toBeTruthy();
    expect(screen.getAllByText(/Should the council raise fares\?, 0 \(no\) to 10 \(yes\)/)).toHaveLength(2);
    expect(asked).toEqual(["?org_id=o1&item_id=i1"]);
  });

  it("creates a two-axis poll for the story", async () => {
    const created: { body: unknown; org: string | null }[] = [];
    let polls: unknown[] = [];
    withSession(async (req) => {
      const p = new URL(req.url).pathname;
      if (req.method === "POST") {
        created.push({ body: await req.json(), org: req.headers.get("x-org-id") });
        polls = [poll("p9", { kind: "scale2d" })];
        return json({ id: "p9", item_id: "i1", kind: "scale2d", axes: {}, opens_at: null, closes_at: null }, 201);
      }
      return json(p === "/api/engage/polls" ? polls : few);
    });
    render(<ReaderPolls orgId="o1" itemId="i1" />);
    expect(await screen.findByText("No polls on this story.")).toBeTruthy();
    fireEvent.click(screen.getByText("Add a poll"));
    fireEvent.change(screen.getByLabelText("Scale question"), { target: { value: "Support the plan?" } });
    fireEvent.change(screen.getByLabelText("Scale low end means"), { target: { value: "against" } });
    fireEvent.click(screen.getByLabelText("Ask a second question"));
    fireEvent.change(screen.getByLabelText("Second scale question"), { target: { value: "How sure are you?" } });
    fireEvent.change(screen.getByLabelText("Second scale highest"), { target: { value: "4" } });
    fireEvent.click(screen.getByLabelText(/without answering before/));
    fireEvent.click(screen.getByText("Create poll"));
    await waitFor(() => expect(created).toHaveLength(1));
    expect(created[0]).toEqual({
      org: "o1",
      body: {
        item_id: "i1",
        kind: "scale2d",
        axes: {
          x: { label: "Support the plan?", min: 0, max: 10, min_label: "against" },
          y: { label: "How sure are you?", min: 0, max: 4 },
          before_required: false,
        },
        opens_at: null,
        closes_at: null,
      },
    });
    expect(await screen.findByText(/Results show once/)).toBeTruthy();
    expect(screen.getByText("Add a poll")).toBeTruthy();
  });

  it("checks the scale and shows the API's refusal", async () => {
    let posts = 0;
    withSession((req) => {
      if (req.method === "POST") {
        posts += 1;
        return json({ error: { type: "http_error", message: "needs the editor role" } }, 403);
      }
      return json([]);
    });
    render(<ReaderPolls orgId="o1" itemId="i1" />);
    fireEvent.click(await screen.findByText("Add a poll"));
    fireEvent.change(screen.getByLabelText("Scale question"), { target: { value: "Support?" } });
    fireEvent.change(screen.getByLabelText("Scale lowest"), { target: { value: "10" } });
    fireEvent.click(screen.getByText("Create poll"));
    expect((await screen.findByRole("alert")).textContent).toBe("Each scale's lowest value must be below its highest.");
    expect(posts).toBe(0);
    fireEvent.change(screen.getByLabelText("Scale lowest"), { target: { value: "0" } });
    fireEvent.click(screen.getByText("Create poll"));
    await waitFor(() => expect(screen.getByRole("alert").textContent).toBe("needs the editor role"));
    expect(posts).toBe(1);
  });
});
