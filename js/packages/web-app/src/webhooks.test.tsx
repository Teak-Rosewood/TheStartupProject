import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "./client";
import * as session from "./session";
import { Webhooks } from "./webhooks";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

const endpoint = (over: Record<string, unknown> = {}) => ({
  id: "ep1", url: "https://hooks.example.com/in", events: ["invoice.paid"], description: "Accounts",
  created_at: "2026-12-16T09:00:00Z", secret_hint: "a1b2", disabled_at: null, disabled_reason: null, ...over,
});
const delivery = (over: Record<string, unknown> = {}) => ({
  id: "d1", event_id: "d1", endpoint_id: "ep1", event: "invoice.paid", status: "failed", attempts: 8,
  last_status: 500, last_error: "HTTP 500: nope", created_at: "2026-12-16T09:05:00Z", next_attempt_at: null,
  delivered_at: null, ...over,
});

type Handler = (req: Request) => Response | Promise<Response>;
function withSession(handler: Handler, role = "admin") {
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

/** Answers the page's reads; `post` handles everything else. */
function api(
  state: { endpoints: unknown[]; deliveries: unknown[] | ((q: URLSearchParams) => unknown[]) },
  post: Handler = () => json({}, 404),
): Handler {
  return (req) => {
    const path = new URL(req.url).pathname;
    if (req.method === "GET" && path.endsWith("/webhooks/events")) return json({ events: ["credits.low", "invoice.paid", "webhook.test"] });
    if (req.method === "GET" && path.endsWith("/webhooks")) return json(state.endpoints);
    if (req.method === "GET" && path.endsWith("/webhook-deliveries"))
      return json(typeof state.deliveries === "function" ? state.deliveries(new URL(req.url).searchParams) : state.deliveries);
    return post(req);
  };
}

const show = () =>
  render(
    <MemoryRouter initialEntries={["/orgs/o1/webhooks"]}>
      <Routes>
        <Route path="/orgs/:orgId/webhooks" element={<Webhooks />} />
      </Routes>
    </MemoryRouter>,
  );

afterEach(() => vi.restoreAllMocks());

describe("webhooks", () => {
  it("is only for owners and admins", async () => {
    const fetcher = withSession(api({ endpoints: [], deliveries: [] }), "member");
    show();
    expect(screen.getByText(/Only owners and admins of Acme/)).toBeTruthy();
    expect(fetcher).not.toHaveBeenCalled();
  });

  it("lists endpoints and failed deliveries, and resends one", async () => {
    let resent = "";
    withSession(
      api({ endpoints: [endpoint()], deliveries: [delivery(), delivery({ id: "d2", status: "delivered", last_error: null })] }, (req) => {
        resent = new URL(req.url).pathname;
        return json({ delivery_id: "d3" }, 202);
      }),
    );
    show();
    expect(await screen.findByText("…a1b2")).toBeTruthy();
    expect(screen.getByText("Accounts")).toBeTruthy();
    expect(await screen.findByText("HTTP 500: nope")).toBeTruthy();
    expect(screen.getByRole("cell", { name: "Failed" })).toBeTruthy();
    expect(screen.getByRole("cell", { name: "Delivered" })).toBeTruthy();
    const [resend] = screen.getAllByRole("button", { name: "Resend" });
    expect(screen.getAllByRole("button", { name: "Resend" })).toHaveLength(1);
    fireEvent.click(resend);
    await waitFor(() => expect(resent).toBe("/api/orgs/o1/webhook-deliveries/d1/resend"));
  });

  it("filters deliveries by status and shows older ones", async () => {
    const asked: string[] = [];
    const page = (prefix: string, n: number) =>
      Array.from({ length: n }, (_, i) => delivery({ id: `${prefix}${i}`, last_error: `${prefix} error ${i}` }));
    withSession(
      api({
        endpoints: [endpoint()],
        deliveries: (q) => {
          asked.push(q.toString());
          if (q.get("before") === "a49") return page("b", 3);
          return q.get("status") === "failed" ? page("a", 50) : [delivery({ status: "delivered", last_error: null })];
        },
      }),
    );
    show();
    expect(await screen.findByRole("cell", { name: "Delivered" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Show older" })).toBeNull();
    fireEvent.change(screen.getByLabelText("Status"), { target: { value: "failed" } });
    expect(await screen.findByText("a error 49")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Show older" }));
    expect(await screen.findByText("b error 2")).toBeTruthy();
    expect(screen.getByText("a error 0")).toBeTruthy(); // the first page stays
    expect(screen.queryByRole("button", { name: "Show older" })).toBeNull();
    expect(asked.at(-1)).toBe("limit=50&status=failed&before=a49");
  });

  it("adds an endpoint for chosen events and shows its secret once", async () => {
    const state = { endpoints: [] as unknown[], deliveries: [] as unknown[] };
    let body: Record<string, unknown> | null = null;
    withSession(
      api(state, async (req) => {
        body = await req.json();
        state.endpoints = [endpoint({ events: ["credits.low"] })];
        return json({ ...endpoint({ events: ["credits.low"] }), secret: "whsec_new" }, 201);
      }),
    );
    show();
    expect(await screen.findByText("No endpoints yet.")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("URL"), { target: { value: " https://hooks.example.com/in " } });
    fireEvent.click(screen.getByLabelText("All events"));
    expect(await screen.findByLabelText("credits.low")).toBeTruthy();
    expect(screen.queryByLabelText("webhook.test")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Add endpoint" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/at least one event/);
    fireEvent.click(screen.getByLabelText("credits.low"));
    fireEvent.click(screen.getByRole("button", { name: "Add endpoint" }));
    expect((await screen.findByRole("status")).textContent).toContain("whsec_new");
    expect(body).toEqual({ url: "https://hooks.example.com/in", events: ["credits.low"], description: "" });
    expect(await screen.findByText("credits.low")).toBeTruthy();
  });

  it("shows a turned-off endpoint and turns it back on", async () => {
    const state = {
      endpoints: [endpoint({ disabled_at: "2026-12-16T10:00:00Z", disabled_reason: "5 deliveries in a row failed" })] as unknown[],
      deliveries: [] as unknown[],
    };
    let called = "";
    withSession(
      api(state, (req) => {
        called = `${req.method} ${new URL(req.url).pathname}`;
        state.endpoints = [endpoint()];
        return json(endpoint());
      }),
    );
    show();
    expect(await screen.findByText("5 deliveries in a row failed")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Turn on" }));
    expect(await screen.findByRole("button", { name: "Turn off" })).toBeTruthy();
    expect(screen.getByText("On")).toBeTruthy();
    expect(called).toBe("POST /api/orgs/o1/webhooks/ep1/enable");
  });

  it("rotates a secret, sends a test and removes an endpoint after asking", async () => {
    const calls: string[] = [];
    const state = { endpoints: [endpoint()] as unknown[], deliveries: [] as unknown[] };
    withSession(
      api(state, (req) => {
        const path = new URL(req.url).pathname;
        calls.push(`${req.method} ${path}`);
        if (path.endsWith("/rotate")) return json({ secret: "whsec_rotated" });
        if (path.endsWith("/test")) return json({ delivery_id: "d9" }, 202);
        state.endpoints = [];
        return new Response(null, { status: 204 });
      }),
    );
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Rotate secret" }));
    expect((await screen.findByRole("status")).textContent).toContain("whsec_rotated");
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    fireEvent.click(screen.getByRole("button", { name: "Send test" }));
    expect(await screen.findByText(/Test event queued/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Remove…" }));
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    expect(await screen.findByText("No endpoints yet.")).toBeTruthy();
    expect(calls).toEqual([
      "POST /api/orgs/o1/webhooks/ep1/rotate",
      "POST /api/orgs/o1/webhooks/ep1/test",
      "DELETE /api/orgs/o1/webhooks/ep1",
    ]);
  });

  it("shows the new secret's ending after a rotation", async () => {
    const state = { endpoints: [endpoint()] as unknown[], deliveries: [] as unknown[] };
    withSession(
      api(state, () => {
        state.endpoints = [endpoint({ secret_hint: "z9y8" })];
        return json({ secret: "whsec_new_z9y8" });
      }),
    );
    show();
    await screen.findByText("…a1b2");
    fireEvent.click(screen.getByRole("button", { name: "Rotate secret" }));
    expect(await screen.findByText("…z9y8")).toBeTruthy();
    expect(screen.getByText("whsec_new_z9y8")).toBeTruthy();
  });

  it("keeps the latest filter's deliveries when an earlier answer arrives late", async () => {
    let answer: () => void = () => {};
    const answers = api({ endpoints: [endpoint()], deliveries: [] });
    withSession((req) => {
      const url = new URL(req.url);
      if (!url.pathname.endsWith("/webhook-deliveries")) return answers(req);
      const status = url.searchParams.get("status");
      if (status === "failed")
        return new Promise<Response>((done) => (answer = () => done(json([delivery({ last_error: "old filter" })]))));
      return json(status === "delivered" ? [delivery({ status: "delivered", last_error: "new filter" })] : []);
    });
    show();
    await screen.findByText("…a1b2");
    fireEvent.change(screen.getByLabelText("Status"), { target: { value: "failed" } });
    fireEvent.change(screen.getByLabelText("Status"), { target: { value: "delivered" } });
    await screen.findByText("new filter");
    await act(async () => answer());
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByText("old filter")).toBeNull();
    expect(screen.getByText("new filter")).toBeTruthy();
  });
});
