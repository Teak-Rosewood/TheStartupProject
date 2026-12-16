import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "./client";
import { Search, snippet } from "./search";
import * as session from "./session";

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

const collections = [
  { id: "c1", name: "docs", embed_model: "m" },
  { id: "c2", name: "help", embed_model: "m" },
];
const doc = (id: string, over: Record<string, unknown> = {}) => ({
  id, title: `Doc ${id}`, status: "ready", error: null, created_at: "2026-12-02T00:00:00Z", ...over,
});

const show = () =>
  render(
    <MemoryRouter initialEntries={["/orgs/o1/search"]}>
      <Routes>
        <Route path="/orgs/:orgId/search" element={<Search />} />
      </Routes>
    </MemoryRouter>,
  );

afterEach(() => vi.restoreAllMocks());

describe("search collections", () => {
  it("cuts a long passage at a word", () => {
    expect(snippet("short  text\n")).toBe("short text");
    expect(snippet("alpha beta gamma delta", 12)).toBe("alpha beta…");
  });

  it("lists a collection's documents and switches collection", async () => {
    const asked: (string | null)[] = [];
    withSession((req) => {
      const url = new URL(req.url);
      if (url.pathname.endsWith("/collections")) return json(collections);
      asked.push(url.searchParams.get("collection"));
      return json(
        url.searchParams.get("collection") === "docs"
          ? [doc("d1"), doc("d2", { status: "failed", error: "could not read the file" })]
          : [],
      );
    }, "member");
    show();
    expect(await screen.findByText(/Doc d1 · Searchable/)).toBeTruthy();
    expect(screen.getByText(/Doc d2 · Failed · could not read the file/)).toBeTruthy();
    // members don't delete or make collections
    expect(screen.queryByText("Delete")).toBeNull();
    expect(screen.queryByText("Make collection")).toBeNull();
    fireEvent.change(screen.getByLabelText("Collection"), { target: { value: "help" } });
    expect(await screen.findByText("No documents in help yet.")).toBeTruthy();
    expect(asked).toEqual(["docs", "help"]);
  });

  it("says when search isn't set up", async () => {
    withSession(() => json({ error: { type: "http_error", message: "Not Found" } }, 404));
    show();
    expect((await screen.findByRole("note")).textContent).toMatch(/isn't set up/);
    expect(screen.queryByText("Make collection")).toBeNull();
  });

  it("runs a search and shows the passages", async () => {
    const bodies: unknown[] = [];
    withSession(async (req) => {
      const p = new URL(req.url).pathname;
      if (p.endsWith("/search")) {
        bodies.push(await req.json());
        return json({
          results: [
            { chunk_id: "k1", document_id: "d1", title: "Refunds", content: "Refunds take five days.", score: 0.8123, source: "https://acme.test/refunds" },
          ],
        });
      }
      return json(p.endsWith("/collections") ? collections : [doc("d1")]);
    }, "member");
    show();
    await screen.findByText(/Doc d1/);
    fireEvent.change(screen.getByLabelText("Search docs"), { target: { value: " how long do refunds take " } });
    fireEvent.click(screen.getByText("Search"));
    const results = await screen.findByRole("list", { name: "Search results" });
    expect(within(results).getByText("Refunds")).toBeTruthy();
    expect(within(results).getByText("(match 0.81)")).toBeTruthy();
    expect(within(results).getByText("Refunds take five days.")).toBeTruthy();
    expect(bodies).toEqual([{ collection: "docs", query: "how long do refunds take", k: 10 }]);
  });

  it("explains a switched-off search", async () => {
    withSession((req) => {
      const p = new URL(req.url).pathname;
      if (p.endsWith("/search"))
        return json({ error: { type: "feature_disabled", message: "search is temporarily unavailable" } }, 503);
      return json(p.endsWith("/collections") ? collections : []);
    }, "member");
    show();
    await screen.findByText("No documents in docs yet.");
    fireEvent.change(screen.getByLabelText("Search docs"), { target: { value: "x" } });
    fireEvent.click(screen.getByText("Search"));
    expect((await screen.findByRole("alert")).textContent).toMatch(/switched off/);
  });

  it("adds text, deletes a document after asking, and makes a collection", async () => {
    const calls: { method: string; path: string; body?: unknown }[] = [];
    let docs = [doc("d1")];
    let cols = [collections[0]];
    withSession(async (req) => {
      const p = new URL(req.url).pathname;
      if (req.method === "GET") return json(p.endsWith("/collections") ? cols : docs);
      if (req.method === "DELETE") {
        calls.push({ method: "DELETE", path: p });
        docs = [];
        return new Response(null, { status: 204 });
      }
      const body = await req.json();
      calls.push({ method: "POST", path: p, body });
      if (p.endsWith("/collections")) {
        cols = [...cols, { id: "c9", name: "faq", embed_model: "m" }];
        return json(cols[1], 201);
      }
      docs = [doc("d3", { title: "Shipping", status: "pending" }), ...docs];
      return json({ id: "d3", status: "pending", title: "Shipping" }, 202);
    });
    show();
    await screen.findByText(/Doc d1/);
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: " Shipping " } });
    fireEvent.change(screen.getByLabelText("Text"), { target: { value: "We ship in two days." } });
    fireEvent.click(screen.getByText("Add to docs"));
    expect((await screen.findByRole("status")).textContent).toMatch(/Added "Shipping"/);
    expect(await screen.findByText(/Shipping · Being indexed/)).toBeTruthy();

    vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
    fireEvent.click(screen.getAllByText("Delete")[1]);
    fireEvent.click(screen.getAllByText("Delete")[1]);
    expect(await screen.findByText("No documents in docs yet.")).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Name"), { target: { value: " faq " } });
    fireEvent.click(screen.getByText("Make collection"));
    await waitFor(() => expect((screen.getByLabelText("Collection") as HTMLSelectElement).value).toBe("faq"));
    expect(calls).toEqual([
      { method: "POST", path: "/api/orgs/o1/vector/documents", body: { collection: "docs", title: "Shipping", text: "We ship in two days." } },
      { method: "DELETE", path: "/api/orgs/o1/vector/documents/d1" },
      { method: "POST", path: "/api/orgs/o1/vector/collections", body: { name: "faq" } },
    ]);
  });
});
