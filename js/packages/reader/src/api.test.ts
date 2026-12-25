import { createApiClient } from "@tsp/api-client";
import { describe, expect, it, vi } from "vitest";
import { ReaderApi, readingReporter } from "./api";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

function api(handler: (req: Request) => Response) {
  const seen: Request[] = [];
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = input instanceof Request ? input : new Request(input, init);
    seen.push(req);
    return handler(req);
  });
  const client = createApiClient({ baseUrl: "https://news.example", token: () => "tok", fetch: fetcher as typeof fetch });
  return { reader: new ReaderApi(client, "pub"), seen };
}

describe("ReaderApi", () => {
  it("sends the publisher with every engage call and the token when signed in", async () => {
    const { reader, seen } = api(() => json([]));
    await reader.polls("budget-vote");
    const url = new URL(seen[0].url);
    expect(url.pathname).toBe("/api/engage/polls");
    expect(Object.fromEntries(url.searchParams)).toEqual({ org_id: "pub", item_id: "budget-vote" });
    expect(seen[0].headers.get("authorization")).toBe("Bearer tok");
  });

  it("answers a poll with a null y on one axis", async () => {
    const { reader, seen } = api(() => json({ points: 0, shift: null }, 201));
    expect(await reader.answer("p1", "before", 3)).toEqual({ points: 0, shift: null });
    expect(seen[0].method).toBe("POST");
    expect(await seen[0].json()).toEqual({ phase: "before", x: 3, y: null });
  });

  it("clamps reading progress to what the API accepts", async () => {
    const { reader, seen } = api(() => json({ read: false, points: 0, badges: [], streak_week_met: false }));
    await reader.ping("i1", { dwell: 12.6, scroll: 1.4, reachedEnd: true });
    expect(new URL(seen[0].url).pathname).toBe("/api/engage/receipts/i1/ping");
    expect(await seen[0].json()).toEqual({ org_id: "pub", dwell: 13, scroll: 1, reached_end: true });
  });

  it("pages takes by side and leaves the side out when showing all", async () => {
    const { reader, seen } = api(() => json({ total: 0, items: [] }));
    await reader.takes("i1", { side: "for", limit: 5, offset: 10 });
    await reader.takes("i1");
    expect(Object.fromEntries(new URL(seen[0].url).searchParams)).toEqual({ org_id: "pub", side: "for", limit: "5", offset: "10" });
    expect(Object.fromEntries(new URL(seen[1].url).searchParams)).toEqual({ org_id: "pub" });
  });

  it("submits a take with PUT and reads the corrections log", async () => {
    const { reader, seen } = api((req) =>
      req.method === "PUT" ? json({ id: "s1", status: "pending" }) : json({ corrections: [{ id: "c1" }] }),
    );
    expect(await reader.submitTake("i1", "for", "Because.")).toEqual({ id: "s1", status: "pending" });
    expect(await seen[0].json()).toEqual({ org_id: "pub", side: "for", body: "Because." });
    expect(await reader.corrections("budget-vote")).toEqual([{ id: "c1" }]);
    expect(new URL(seen[1].url).pathname).toBe("/api/public/cms/items/budget-vote/corrections");
  });

  it("throws the API's error envelope", async () => {
    const { reader } = api(() => json({ error: { type: "submission_rejected", message: "Read it first." } }, 422));
    await expect(reader.submitTake("i1", "for", "x")).rejects.toMatchObject({ status: 422, type: "submission_rejected", message: "Read it first." });
  });

  it("asks for published stories with the reader's filters", async () => {
    const { reader, seen } = api(() => json({ stories: [], total: 0, topics: [], months: [] }));
    await reader.stories({ q: "city budget", topic: "money", month: "2026-12", limit: 10, offset: 20 });
    await reader.topics();
    await reader.months("money");
    await reader.related("budget-vote", 4);
    await reader.story("budget-vote", "hi");
    expect(seen.map((r) => new URL(r.url)).map((u) => u.pathname + u.search)).toEqual([
      "/api/public/cms/stories?q=city%20budget&topic=money&month=2026-12&limit=10&offset=20",
      "/api/public/cms/topics",
      "/api/public/cms/months?topic=money",
      "/api/public/cms/stories/budget-vote/related?limit=4",
      "/api/public/cms/stories/budget-vote?lang=hi",
    ]);
  });
});

describe("readingReporter", () => {
  it("passes each answer on and swallows a failed ping", async () => {
    const results: unknown[] = [];
    const ping = vi
      .fn()
      .mockResolvedValueOnce({ read: true, points: 5, badges: [], streak_week_met: true })
      .mockRejectedValueOnce(new Error("404"));
    const report = readingReporter({ ping }, "i1", (r) => results.push(r));
    report({ dwell: 30, scroll: 1, reachedEnd: true });
    report({ dwell: 31, scroll: 1, reachedEnd: true });
    await new Promise((r) => setTimeout(r, 0));
    expect(ping).toHaveBeenCalledTimes(2);
    expect(results).toEqual([{ read: true, points: 5, badges: [], streak_week_met: true }]);
  });
});
