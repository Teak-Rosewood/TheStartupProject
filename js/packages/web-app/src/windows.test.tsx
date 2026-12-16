import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "./client";
import * as session from "./session";
import { splitList, Windows } from "./windows";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

const win = (over: Record<string, unknown> = {}) => ({
  name: "General election", starts_at: "2026-12-01T00:00:00Z", ends_at: "2099-01-01T00:00:00Z", region: null,
  block_types: ["poll_results"], require_check: ["window_review"], running: true, ...over,
});

type Handler = (req: Request) => Response | Promise<Response>;
function withSession(handler: Handler, role = "owner") {
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) =>
    handler(input instanceof Request ? input : new Request(input, init)),
  );
  vi.spyOn(session, "useSession").mockReturnValue({
    cfg: {} as never, api: {} as never, client: apiClient(() => "tok", fetcher as typeof fetch),
    reload: async () => {}, signOut: async () => {},
    me: { sub: "s", email: "a@b.c", name: null, organizations: [{ id: "o1", name: "Acme", slug: "acme", role }] },
  });
  return fetcher;
}

const show = () =>
  render(
    <MemoryRouter initialEntries={["/orgs/o1/windows"]}>
      <Routes>
        <Route path="/orgs/:orgId/windows" element={<Windows />} />
      </Routes>
    </MemoryRouter>,
  );

afterEach(() => vi.restoreAllMocks());

describe("restricted-mode windows", () => {
  it("splits comma lists", () => {
    expect(splitList(" poll_results, ,opinion ")).toEqual(["poll_results", "opinion"]);
  });

  it("lists windows for members without the controls to change them", async () => {
    withSession(() => json([win(), win({ name: "Court case", running: false, region: "IN-KA", block_types: [] })]), "member");
    show();
    expect(await screen.findByText("General election")).toBeTruthy();
    expect(screen.getByText("Running")).toBeTruthy();
    expect(screen.getByText("IN-KA")).toBeTruthy();
    expect(screen.getByText("Ended")).toBeTruthy();
    expect(screen.queryByRole("form", { name: "New window" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Remove…" })).toBeNull();
  });

  it("lets an owner start a window with its rules", async () => {
    let posted: Record<string, unknown> | null = null;
    let list = [] as unknown[];
    const fetcher = withSession(async (req) => {
      if (req.method === "POST") {
        posted = await req.json();
        list = [win()];
        return json(win(), 201);
      }
      return json(list);
    });
    show();
    expect(await screen.findByText("No windows yet.")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: " General election " } });
    fireEvent.change(screen.getByLabelText("From"), { target: { value: "2026-12-01T00:00" } });
    fireEvent.change(screen.getByLabelText("To"), { target: { value: "2027-01-01T00:00" } });
    fireEvent.change(screen.getByLabelText(/Blocked story types/), { target: { value: "poll_results, opinion" } });
    fireEvent.change(screen.getByLabelText(/Checks needed/), { target: { value: "window_review" } });
    fireEvent.click(screen.getByRole("button", { name: "Start window" }));
    expect(await screen.findByText("General election")).toBeTruthy();
    expect(posted).toMatchObject({
      name: "General election",
      region: null,
      block_types: ["poll_results", "opinion"],
      require_check: ["window_review"],
    });
    expect(String((posted as unknown as { starts_at: string }).starts_at)).toMatch(/Z$/);
    const req = fetcher.mock.calls.map(([r]) => r as Request).find((r) => r.method === "POST")!;
    expect(req.headers.get("x-org-id")).toBe("o1");
  });

  it("refuses a window that ends before it starts without asking the API", async () => {
    const fetcher = withSession(() => json([]));
    show();
    await screen.findByText("No windows yet.");
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Backwards" } });
    fireEvent.change(screen.getByLabelText("From"), { target: { value: "2027-01-01T00:00" } });
    fireEvent.change(screen.getByLabelText("To"), { target: { value: "2026-12-01T00:00" } });
    fireEvent.click(screen.getByRole("button", { name: "Start window" }));
    expect((await screen.findByRole("alert")).textContent).toContain("end after it starts");
    expect(fetcher.mock.calls.every(([r]) => (r as Request).method === "GET")).toBe(true);
  });

  it("asks before removing a window", async () => {
    let list = [win()];
    const deleted: string[] = [];
    withSession((req) => {
      if (req.method === "DELETE") {
        deleted.push(decodeURIComponent(new URL(req.url).pathname));
        list = [];
        return new Response(null, { status: 204 });
      }
      return json(list);
    });
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Remove…" }));
    fireEvent.click(screen.getByRole("button", { name: "Keep" }));
    expect(deleted).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: "Remove…" }));
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    await waitFor(() => expect(screen.getByText("No windows yet.")).toBeTruthy());
    expect(deleted).toEqual(["/api/cms/windows/General election"]);
  });
});
