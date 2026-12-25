import { describe, expect, it, vi } from "vitest";
import { ApiError, createApiClient, type Schemas, unwrap } from "./index";

const BASE = "http://api.test";
const json = (body: unknown, status = 200, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json", ...headers } });

const item: Schemas["ItemDetail"] = {
  id: "11111111-1111-1111-1111-111111111111", type: "article", slug: "pancakes", state: "draft", lang: "en",
  current_version_id: null, published_version_id: null, publish_at: null, lifecycle: "open",
  review_due_at: null, frozen_at: null, frozen_reason: null, topics: [], versions: [], variants: [],
};

describe("createApiClient", () => {
  it("fills path parameters and sends the bearer token", async () => {
    const f = vi.fn().mockResolvedValue(json(item));
    const api = createApiClient({ baseUrl: BASE, token: () => "tok", fetch: f });
    const got = await unwrap(api.GET("/api/cms/items/{item_id}", { params: { path: { item_id: item.id } } }));
    expect(got.slug).toBe("pancakes");
    const req: Request = f.mock.calls[0][0];
    expect(req.method).toBe("GET");
    expect(new URL(req.url).pathname).toBe(`/api/cms/items/${item.id}`);
    expect(req.headers.get("Authorization")).toBe("Bearer tok");
  });

  it("sends JSON bodies and resolves async tokens", async () => {
    const f = vi.fn().mockResolvedValue(json({ ...item, versions: undefined }, 201));
    const api = createApiClient({ baseUrl: "https://api.example.com", token: async () => "late", fetch: f });
    await unwrap(api.POST("/api/cms/items", { body: { type: "article", slug: "pancakes" } }));
    const req: Request = f.mock.calls[0][0];
    expect(req.url).toBe("https://api.example.com/api/cms/items");
    expect(req.headers.get("Authorization")).toBe("Bearer late");
    expect(await req.json()).toEqual({ type: "article", slug: "pancakes" });
  });

  it("omits Authorization when signed out", async () => {
    const f = vi.fn().mockResolvedValue(json([]));
    await unwrap(createApiClient({ baseUrl: BASE, token: () => undefined, fetch: f }).GET("/api/billing/plans"));
    expect((f.mock.calls[0][0] as Request).headers.get("Authorization")).toBeNull();
  });
});

describe("unwrap", () => {
  it("turns the error envelope into ApiError", async () => {
    const f = vi.fn().mockResolvedValue(
      json({ error: { type: "consent_required", message: "accept terms", details: { documents: ["terms"] }, request_id: "r1" } }, 403),
    );
    const err = await unwrap(createApiClient({ baseUrl: BASE, fetch: f }).GET("/api/me")).catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({ status: 403, type: "consent_required", message: "accept terms", details: { documents: ["terms"] }, requestId: "r1" });
  });

  it("understands the older {detail} errors", async () => {
    const f = vi.fn().mockResolvedValue(json({ detail: { type: "invalid_api_key", message: "bad" } }, 401));
    await expect(unwrap(createApiClient({ baseUrl: BASE, fetch: f }).GET("/api/me"))).rejects.toMatchObject({ type: "invalid_api_key", message: "bad" });
    f.mockResolvedValue(json({ detail: "not found" }, 404));
    await expect(unwrap(createApiClient({ baseUrl: BASE, fetch: f }).GET("/api/me"))).rejects.toMatchObject({ status: 404, type: "http_error", message: "not found" });
  });

  it("falls back to the status for bodies that are not JSON", async () => {
    const f = vi.fn().mockResolvedValue(new Response("upstream down", { status: 502, statusText: "Bad Gateway", headers: { "x-request-id": "r2" } }));
    await expect(unwrap(createApiClient({ baseUrl: BASE, fetch: f }).GET("/api/me"))).rejects.toMatchObject({ status: 502, message: "Bad Gateway", requestId: "r2" });
  });

  it("returns undefined for 204", async () => {
    const f = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));
    const api = createApiClient({ baseUrl: BASE, fetch: f });
    await expect(
      unwrap(api.DELETE("/api/orgs/{org_id}/api-keys/{key_id}", { params: { path: { org_id: "o", key_id: "k" } } })),
    ).resolves.toBeUndefined();
  });
});

// Compile-time checks: `npm run typecheck` fails if the schema stops matching these calls.
export function typeChecks() {
  const api = createApiClient();
  // @ts-expect-error unknown path
  void api.GET("/api/no-such-route");
  // @ts-expect-error missing required path parameter
  void api.GET("/api/cms/items/{item_id}", {});
  // @ts-expect-error slug is required in the body
  void api.POST("/api/cms/items", { body: { type: "article" } });
}
