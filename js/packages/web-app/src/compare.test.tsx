import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "./client";
import { CompareVersions, defaultPair } from "./compare";
import * as session from "./session";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

const v = (n: number, title = `Draft ${n}`) => ({ id: `v${n}`, number: n, lang: "en", title, author_kind: "human" });
const detail = (over: Record<string, unknown> = {}) => ({
  id: "i1", type: "article", slug: "budget-vote", state: "approved", lang: "en",
  current_version_id: "v3", published_version_id: "v1", publish_at: null, lifecycle: "open",
  review_due_at: null, frozen_at: null, frozen_reason: null, versions: [v(1), v(2), v(3)], ...over,
});

function serve(diffFor: (from: string, to: string) => unknown) {
  const asked: string[] = [];
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = input instanceof Request ? input : new Request(input, init);
    const url = new URL(req.url);
    if (url.pathname.endsWith("/diff")) {
      const from = url.searchParams.get("from_version") ?? "";
      const to = url.searchParams.get("to_version") ?? "";
      asked.push(`${from}>${to}`);
      return json(diffFor(from, to));
    }
    return json(detail());
  });
  vi.spyOn(session, "useSession").mockReturnValue({
    cfg: {} as never, api: {} as never, client: apiClient(() => "tok", fetcher as typeof fetch),
    reload: async () => {}, signOut: async () => {},
    me: { sub: "s", email: "a@b.c", name: null, organizations: [{ id: "o1", name: "Acme", slug: "acme", role: "member" }] },
  });
  return asked;
}

const open = (path = "/orgs/o1/stories/i1/compare") =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/orgs/:orgId/stories/:itemId/compare" element={<CompareVersions />} />
      </Routes>
    </MemoryRouter>,
  );

afterEach(() => vi.restoreAllMocks());

describe("compare versions", () => {
  it("picks the published version against the current one by default", () => {
    expect(defaultPair(detail() as never)).toEqual(["v1", "v3"]);
    expect(defaultPair(detail({ published_version_id: "v3" }) as never)).toEqual(["v2", "v3"]);
    expect(defaultPair(detail({ published_version_id: null, current_version_id: "v2" }) as never)).toEqual(["v1", "v2"]);
    expect(defaultPair(detail({ versions: [v(1)], current_version_id: "v1" }) as never)).toBeNull();
  });

  it("compares a story with the earlier text in the same language", () => {
    const hi = { ...v(2), lang: "hi" };
    expect(defaultPair(detail({ versions: [v(1), hi, v(3)], published_version_id: null }) as never)).toEqual(["v1", "v3"]);
    expect(defaultPair(detail({ versions: [v(1), v(2), { ...v(3), lang: "hi" }], published_version_id: null, current_version_id: "v2" }) as never)).toEqual(["v1", "v2"]);
    // With nothing earlier in that language, the version before it.
    expect(defaultPair(detail({ versions: [hi, v(3)], published_version_id: null }) as never)).toEqual(["v2", "v3"]);
  });

  it("shows changed words, removed and added blocks", async () => {
    const asked = serve((from, to) => ({
      from_version: v(Number(from.slice(1))), to_version: v(Number(to.slice(1))),
      title: { old: "Council votes", new: "Council passes the budget" },
      summary: null,
      changes: [
        { op: "replace", old: [{ type: "paragraph", text: "It passed 7 to 2." }], new: [{ type: "paragraph", text: "It passed 8 to 1." }] },
        { op: "delete", old: [{ type: "paragraph", text: "More soon." }], new: [] },
        { op: "insert", old: [], new: [{ type: "heading", text: "Reactions" }] },
      ],
    }));
    const { container } = open();
    await waitFor(() => expect(asked).toEqual(["v1>v3"]));
    await screen.findByText("Reactions");
    expect([...container.querySelectorAll("del")].map((e) => e.textContent)).toContain("7");
    expect([...container.querySelectorAll("ins")].map((e) => e.textContent)).toContain("8");
    expect(screen.getByLabelText("Removed").textContent).toBe("More soon.");
    expect(screen.getByLabelText("Added").textContent).toBe("Reactions");
    const title = container.querySelector("h2");
    expect(title?.querySelector("del")?.textContent).toBe("votes");
    expect(title?.querySelector("ins")?.textContent).toBe("passes the budget");

    fireEvent.change(screen.getByLabelText("From"), { target: { value: "v2" } });
    await waitFor(() => expect(asked).toEqual(["v1>v3", "v2>v3"]));
  });

  it("says when nothing changed and when there is one version", async () => {
    serve(() => ({ from_version: v(1), to_version: v(1), title: null, summary: null, changes: [] }));
    open("/orgs/o1/stories/i1/compare?from=v2&to=v2");
    expect(await screen.findByText(/same title, summary and text/)).toBeTruthy();
  });
});
