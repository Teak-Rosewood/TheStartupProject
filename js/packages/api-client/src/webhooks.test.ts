import { describe, expect, it } from "vitest";
import { readWebhookEvent, verifyWebhookSignature } from "./webhooks";

// Signed by the Python side: tsp.notify.webhooks.signature_header(["whsec_new", "whsec_old"], T, body).
const T = 1797400000;
const BODY =
  '{"created_at":"2026-12-16T10:00:00+00:00","data":{"currency":"INR","note":"caf\\u00e9","total":118000},"id":"evt_1","org_id":"o1","type":"invoice.paid"}';
const NEW = "66e06101417e87105f54af84261771ba6b53fcdd5384fd8209a5599744d9688f";
const OLD = "2566ffea043fca425e63e21151f635437fb1bf4e9c2b58907a045afff3b1a60a";
const HEADER = `t=${T},v1=${NEW},v1=${OLD}`;

describe("verifyWebhookSignature", () => {
  it("accepts a signature made by the API, with either secret after a rotation", async () => {
    expect(await verifyWebhookSignature("whsec_new", HEADER, BODY, { now: T })).toBe(true);
    expect(await verifyWebhookSignature("whsec_old", `t=${T},v1=${OLD}`, BODY, { now: T })).toBe(true);
    expect(await verifyWebhookSignature(["whsec_other", "whsec_new"], `t=${T},v1=${NEW}`, BODY, { now: T })).toBe(true);
    expect(await verifyWebhookSignature("whsec_new", HEADER, new TextEncoder().encode(BODY), { now: T })).toBe(true);
  });

  it("refuses a changed body, a wrong secret, an old timestamp and a broken header", async () => {
    expect(await verifyWebhookSignature("whsec_new", HEADER, BODY.replace("118000", "1"), { now: T })).toBe(false);
    expect(await verifyWebhookSignature("whsec_wrong", HEADER, BODY, { now: T })).toBe(false);
    expect(await verifyWebhookSignature("whsec_new", HEADER, BODY, { now: T + 301 })).toBe(false);
    expect(await verifyWebhookSignature("whsec_new", HEADER, BODY, { now: T - 301 })).toBe(false);
    expect(await verifyWebhookSignature("whsec_new", HEADER, BODY, { now: T + 3600, tolerance: 7200 })).toBe(true);
    expect(await verifyWebhookSignature("whsec_new", `t=${T + 1},v1=${NEW}`, BODY, { now: T })).toBe(false);
    expect(await verifyWebhookSignature("whsec_new", `v1=${NEW}`, BODY, { now: T })).toBe(false);
    expect(await verifyWebhookSignature("whsec_new", `t=${T}`, BODY, { now: T })).toBe(false);
    expect(await verifyWebhookSignature("whsec_new", null, BODY, { now: T })).toBe(false);
  });
});

describe("readWebhookEvent", () => {
  it("returns the event when the signature holds and null otherwise", async () => {
    const event = await readWebhookEvent<{ total: number; note: string }>("whsec_new", HEADER, BODY, { now: T });
    expect(event).toMatchObject({ id: "evt_1", type: "invoice.paid", org_id: "o1" });
    expect(event?.data.total).toBe(118000);
    expect(event?.data.note).toBe("café");
    expect(await readWebhookEvent("whsec_wrong", HEADER, BODY, { now: T })).toBeNull();
  });
});
