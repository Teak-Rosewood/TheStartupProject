import { describe, expect, it, vi } from "vitest";
import { accountApi } from "./account";
import { apiClient, ClientError, unwrap } from "./client";
import { loadConfig } from "./config";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

describe("accountApi", () => {
  const call = (f: ReturnType<typeof vi.fn>) => f.mock.calls[0][0] as Request;

  it("sends the bearer token and JSON body", async () => {
    const f = vi.fn().mockResolvedValue(json({ id: "o1", name: "Acme", slug: "acme", role: "owner" }, 201));
    await accountApi(apiClient(() => "tok", f)).createOrg("Acme");
    const req = call(f);
    expect(new URL(req.url).pathname).toBe("/api/orgs");
    expect(req.method).toBe("POST");
    expect(req.headers.get("Authorization")).toBe("Bearer tok");
    expect(await req.json()).toEqual({ name: "Acme" });
  });

  it("omits Authorization when signed out", async () => {
    const f = vi.fn().mockResolvedValue(json([]));
    await accountApi(apiClient(() => undefined, f)).plans();
    expect(call(f).headers.get("Authorization")).toBeNull();
  });

  it("turns the error envelope into ClientError", async () => {
    const f = vi.fn().mockResolvedValue(json({ error: { type: "consent_required", message: "accept terms", details: { documents: ["terms"] } } }, 403));
    const err = await accountApi(apiClient(() => "t", f)).me().catch((e) => e);
    expect(err).toBeInstanceOf(ClientError);
    expect(err).toMatchObject({ status: 403, type: "consent_required", message: "accept terms", details: { documents: ["terms"] } });
  });

  it("understands the older {detail: {type, message}} errors", async () => {
    const f = vi.fn().mockResolvedValue(json({ detail: { type: "invalid_api_key", message: "bad" } }, 401));
    await expect(accountApi(apiClient(() => "t", f)).me()).rejects.toMatchObject({ type: "invalid_api_key", message: "bad" });
  });

  it("returns undefined for 204", async () => {
    const f = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));
    await expect(accountApi(apiClient(() => "t", f)).revokeKey("o", "k")).resolves.toBeUndefined();
    expect(new URL(call(f).url).pathname).toBe("/api/orgs/o/api-keys/k");
  });

  it("gets the invoice PDF's signed link instead of the JSON body", async () => {
    const f = vi.fn().mockResolvedValue(json({ url: "https://files.example/inv.pdf?sig=1" }));
    await expect(accountApi(apiClient(() => "t", f)).invoicePdfUrl("o", "i")).resolves.toBe(
      "https://files.example/inv.pdf?sig=1",
    );
    expect(new URL(call(f).url).pathname).toBe("/api/orgs/o/invoices/i/pdf");
  });
});

describe("loadConfig", () => {
  it("rejects the placeholder file shipped in public/", async () => {
    const f = vi.fn().mockResolvedValue(json({ issuer: "https://x/POOL_ID", clientId: "WEB_CLIENT_ID", hostedLoginUrl: "https://h" }));
    await expect(loadConfig(f)).rejects.toThrow(/not set/);
  });
  it("accepts real values", async () => {
    const cfg = { issuer: "https://i", clientId: "abc", hostedLoginUrl: "https://h", razorpayScript: "s" };
    await expect(loadConfig(vi.fn().mockResolvedValue(json(cfg)))).resolves.toEqual(cfg);
  });
});

describe("apiClient", () => {
  it("calls the same-origin API with the session's token", async () => {
    const f = vi.fn().mockResolvedValue(json([{ code: "pro" }]));
    const plans = await unwrap(apiClient(() => "tok", f).GET("/api/billing/plans"));
    expect(plans).toEqual([{ code: "pro" }]);
    const req: Request = f.mock.calls[0][0];
    expect(new URL(req.url).pathname).toBe("/api/billing/plans");
    expect(req.headers.get("Authorization")).toBe("Bearer tok");
  });
});
