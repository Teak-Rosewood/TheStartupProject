import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "./client";
import { Crawl, PAGE_SIZE, patterns } from "./crawl";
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

const source = (over: Record<string, unknown> = {}) => ({
  id: "s1", collection_id: "c1", seed_url: "https://acme.test/docs", sitemap_url: null, include: [], exclude: [],
  max_depth: 2, max_pages: 500, render: "never", refresh_hours: 168, status: "active",
  last_run_at: null, created_at: "2026-12-01T00:00:00Z", ...over,
});
const collections = [{ id: "c1", name: "docs", embed_model: "m" }];
const page = (i: number, over: Record<string, unknown> = {}) => ({
  id: `p${i}`, url: `https://acme.test/docs/${i}`, final_url: null, depth: 1, status: "ok", error: null,
  http_status: 200, fetched_at: "2026-12-02T00:00:00Z", document_id: null, ...over,
});

const path = (req: Request) => new URL(req.url).pathname;
const show = () =>
  render(
    <MemoryRouter initialEntries={["/orgs/o1/crawl"]}>
      <Routes>
        <Route path="/orgs/:orgId/crawl" element={<Crawl />} />
      </Routes>
    </MemoryRouter>,
  );

afterEach(() => vi.restoreAllMocks());

describe("crawl", () => {
  it("splits patterns on lines and commas", () => {
    expect(patterns(" /docs/*\n\n/blog/*, /a ")).toEqual(["/docs/*", "/blog/*", "/a"]);
  });

  it("shows sources to members without the admin controls", async () => {
    withSession((req) => json(path(req).endsWith("/collections") ? collections : [source()]), "member");
    show();
    expect(await screen.findByText("https://acme.test/docs")).toBeTruthy();
    expect(await screen.findByText(/into docs/)).toBeTruthy();
    expect(screen.getByText("Pages")).toBeTruthy();
    expect(screen.queryByText("Pause")).toBeNull();
    expect(screen.queryByText("Add a website")).toBeNull();
  });

  it("says when crawling isn't set up or is switched off", async () => {
    withSession((req) =>
      path(req).endsWith("/collections") ? json([]) : json({ error: { type: "http_error", message: "Not Found" } }, 404),
    );
    const { unmount } = show();
    expect((await screen.findByRole("note")).textContent).toMatch(/isn't set up/);
    expect(screen.queryByText("Add a website")).toBeNull();
    unmount();
    vi.restoreAllMocks();
    withSession((req) =>
      path(req).endsWith("/collections")
        ? json([])
        : json({ error: { type: "feature_disabled", message: "crawl is disabled" } }, 503),
    );
    show();
    expect((await screen.findByRole("note")).textContent).toMatch(/switched off/);
  });

  it("adds a website into a new collection", async () => {
    const posts: { path: string; body: unknown }[] = [];
    withSession(async (req) => {
      if (req.method === "POST") {
        posts.push({ path: path(req), body: await req.json() });
        return path(req).endsWith("/collections") ? json({ id: "c2", name: "help", embed_model: "m" }, 201) : json(source(), 201);
      }
      return json(path(req).endsWith("/collections") ? collections : []);
    });
    show();
    expect(await screen.findByText("No websites yet.")).toBeTruthy();
    await screen.findByRole("option", { name: "docs" });
    fireEvent.change(screen.getByLabelText("Website address"), { target: { value: " https://help.acme.test " } });
    fireEvent.change(screen.getByLabelText("Collection"), { target: { value: "__new__" } });
    fireEvent.change(screen.getByLabelText("New collection name"), { target: { value: "help" } });
    fireEvent.change(screen.getByLabelText(/Skip pages matching/), { target: { value: "/tag/*\n/print/*" } });
    fireEvent.change(screen.getByLabelText("Run page scripts"), { target: { value: "auto" } });
    fireEvent.click(screen.getByText("Add website"));
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts[0]).toEqual({ path: "/api/orgs/o1/vector/collections", body: { name: "help" } });
    expect(posts[1].path).toBe("/api/orgs/o1/crawl/sources");
    expect(posts[1].body).toMatchObject({
      collection: "help", seed_url: "https://help.acme.test", sitemap_url: null, include: [],
      exclude: ["/tag/*", "/print/*"], max_depth: 2, max_pages: 500, render: "auto", refresh_hours: 168,
    });
  });

  it("uses an existing collection without making one and shows the API's error", async () => {
    const posts: string[] = [];
    withSession(async (req) => {
      if (req.method === "POST") {
        posts.push(path(req));
        return json({ error: { type: "unsafe_url", message: "that address is not allowed" } }, 422);
      }
      return json(path(req).endsWith("/collections") ? collections : []);
    });
    show();
    await screen.findByRole("option", { name: "docs" });
    fireEvent.change(screen.getByLabelText("Website address"), { target: { value: "http://10.0.0.1" } });
    fireEvent.click(screen.getByText("Add website"));
    expect((await screen.findByRole("alert")).textContent).toBe("that address is not allowed");
    expect(posts).toEqual(["/api/orgs/o1/crawl/sources"]);
  });

  it("pauses, resumes, crawls again and deletes after asking", async () => {
    let status = "active";
    const calls: string[] = [];
    withSession(async (req) => {
      if (req.method === "GET") return json(path(req).endsWith("/collections") ? collections : [source({ status })]);
      calls.push(`${req.method} ${path(req)}`);
      if (req.method === "PATCH") {
        status = ((await req.json()) as { status: string }).status;
        return json(source({ status }));
      }
      if (req.method === "DELETE") return json({ deleting: true }, 202);
      return json({ queued: true }, 202);
    });
    show();
    fireEvent.click(await screen.findByText("Pause"));
    fireEvent.click(await screen.findByText("Resume"));
    fireEvent.click(await screen.findByText("Pause"));
    await screen.findByText("Resume");
    expect((screen.getByText("Crawl now") as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByText("Resume"));
    await screen.findByText("Pause");
    fireEvent.click(screen.getByText("Crawl now"));
    expect((await screen.findByRole("status")).textContent).toMatch(/Crawling https:\/\/acme\.test\/docs again/);
    const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
    fireEvent.click(screen.getByText("Delete"));
    fireEvent.click(screen.getByText("Delete"));
    await waitFor(() => expect(calls.filter((c) => c.startsWith("DELETE"))).toHaveLength(1));
    expect(confirm).toHaveBeenCalledTimes(2);
    expect(calls).toEqual([
      "PATCH /api/orgs/o1/crawl/sources/s1",
      "PATCH /api/orgs/o1/crawl/sources/s1",
      "PATCH /api/orgs/o1/crawl/sources/s1",
      "PATCH /api/orgs/o1/crawl/sources/s1",
      "POST /api/orgs/o1/crawl/sources/s1/recrawl",
      "DELETE /api/orgs/o1/crawl/sources/s1",
    ]);
  });

  it("lists a source's pages, filters by status and loads more", async () => {
    const queries: string[] = [];
    withSession((req) => {
      const url = new URL(req.url);
      if (url.pathname.endsWith("/pages")) {
        queries.push(url.search);
        const offset = Number(url.searchParams.get("offset"));
        if (url.searchParams.get("status") === "error")
          return json([page(1, { status: "error", error: "HTTP 500 for x", http_status: 500 })]);
        return json(offset === 0 ? Array.from({ length: PAGE_SIZE }, (_, i) => page(i)) : [page(PAGE_SIZE)]);
      }
      return json(url.pathname.endsWith("/collections") ? collections : [source()]);
    }, "member");
    show();
    fireEvent.click(await screen.findByText("Pages"));
    expect(await screen.findByText(/acme\.test\/docs\/99 /)).toBeTruthy();
    fireEvent.click(screen.getByText("Show more pages"));
    expect(await screen.findByText(/acme\.test\/docs\/100 /)).toBeTruthy();
    expect(screen.queryByText("Show more pages")).toBeNull();
    fireEvent.change(screen.getByLabelText("Pages of https://acme.test/docs"), { target: { value: "error" } });
    expect(await screen.findByText(/Failed \(HTTP 500\) · HTTP 500 for x/)).toBeTruthy();
    expect(screen.queryByText(/acme\.test\/docs\/99 /)).toBeNull();
    expect(queries).toEqual(["?limit=100&offset=0", "?limit=100&offset=100", "?status=error&limit=100&offset=0"]);
  });

  it("keeps the latest filter's pages when an earlier answer arrives late", async () => {
    let answer: () => void = () => {};
    withSession((req) => {
      const url = new URL(req.url);
      if (url.pathname.endsWith("/pages")) {
        const status = url.searchParams.get("status");
        if (status === "ok") return new Promise<Response>((done) => (answer = () => done(json([page(1)]))));
        return json(status === "error" ? [page(2, { status: "error" })] : []);
      }
      return json(url.pathname.endsWith("/collections") ? collections : [source()]);
    }, "member");
    show();
    fireEvent.click(await screen.findByText("Pages"));
    const filter = await screen.findByLabelText("Pages of https://acme.test/docs");
    fireEvent.change(filter, { target: { value: "ok" } });
    fireEvent.change(filter, { target: { value: "error" } });
    expect(await screen.findByText(/acme\.test\/docs\/2 /)).toBeTruthy();
    answer();
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByText(/acme\.test\/docs\/1 /)).toBeNull();
  });
});
