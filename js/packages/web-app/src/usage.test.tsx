import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "./client";
import * as session from "./session";
import { errorRate, Usage } from "./usage";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

const summary = (days: number) => ({
  days,
  requests: 1200,
  tokens_in: 50000,
  tokens_out: 120000,
  credits: 340,
  errors: 30,
  blocked: 2,
  by_model: [
    { model: "llama-3.3-70b", requests: 1000, credits: 300, tokens_in: 40000, tokens_out: 100000, errors: 30, p50_ms: 850, p95_ms: 2400 },
    { model: "text-embedding-3-small", requests: 200, credits: 40, tokens_in: 10000, tokens_out: 0, errors: 0, p50_ms: null, p95_ms: null },
  ],
  by_kind: [
    { kind: "ai.chat", requests: 1000, credits: 300 },
    { kind: "ai.embed", requests: 200, credits: 40 },
  ],
  by_day: [{ day: "2026-12-15", requests: 1200, credits: 340, errors: 30 }],
});

function withSession(handler: (req: Request) => Response, role = "admin") {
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
    <MemoryRouter initialEntries={["/orgs/o1/usage"]}>
      <Routes>
        <Route path="/orgs/:orgId/usage" element={<Usage />} />
      </Routes>
    </MemoryRouter>,
  );

afterEach(() => vi.restoreAllMocks());

describe("usage", () => {
  it("is only for owners and admins", () => {
    const fetcher = withSession(() => json(summary(30)), "member");
    show();
    expect(screen.getByText(/Only owners and admins of Acme see its usage/)).toBeTruthy();
    expect(fetcher).not.toHaveBeenCalled();
  });

  it("shows totals, cost and latency by model, kind and day, and changes the period", async () => {
    const asked: string[] = [];
    withSession((req) => {
      const url = new URL(req.url);
      expect(url.pathname).toBe("/api/orgs/o1/usage");
      asked.push(url.searchParams.get("days") ?? "");
      return json(summary(Number(url.searchParams.get("days"))));
    });
    show();
    await screen.findByText("llama-3.3-70b");
    expect(asked).toEqual(["30"]);
    expect(screen.getAllByText("340").length).toBe(2); // the total and the one day
    expect(screen.getByText("30 (2.4%)")).toBeTruthy();
    expect(screen.getByText("Blocked by content rules")).toBeTruthy();
    expect(screen.getByRole("cell", { name: "850 ms" })).toBeTruthy();
    expect(screen.getByRole("cell", { name: "2.4 s" })).toBeTruthy();
    expect(screen.getByRole("cell", { name: "Embeddings" })).toBeTruthy();
    expect(screen.getByRole("cell", { name: "2026-12-15" })).toBeTruthy();
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "7" } });
    await waitFor(() => expect(asked).toEqual(["30", "7"]));
  });

  it("says when there were no calls", async () => {
    withSession(() =>
      json({ days: 30, requests: 0, tokens_in: 0, tokens_out: 0, credits: 0, errors: 0, blocked: 0, by_model: [], by_kind: [], by_day: [] }),
    );
    show();
    expect(await screen.findByText("No AI calls in the last 30 days.")).toBeTruthy();
  });

  it("shows an error from the API", async () => {
    withSession(() => json({ error: { type: "forbidden", message: "not an admin" } }, 403));
    show();
    expect(await screen.findByRole("alert")).toBeTruthy();
  });

  it("counts the failed share of calls that reached a model", () => {
    expect(errorRate(0, 0)).toBe("–");
    expect(errorRate(99, 1)).toBe("1.0%");
  });
});
