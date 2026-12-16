import { beforeEach, describe, expect, it, vi } from "vitest";
import { readFirstTouch, referralLink, sendSignupAttribution } from "./attribution";
import { apiClient } from "./client";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

function clientWith(status = 200) {
  const calls: [string, unknown][] = [];
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = input instanceof Request ? input : new Request(input, init);
    calls.push([new URL(req.url).pathname, await req.json()]);
    return json({ attribution_saved: true, referral_credited: true, linked: 2 }, status);
  });
  return { client: apiClient(() => "tok", fetcher as typeof fetch), calls };
}

beforeEach(() => localStorage.clear());

describe("sign-up attribution", () => {
  it("reads what the landing site stored, splitting off the referral code", () => {
    expect(readFirstTouch()).toBeNull();
    localStorage.setItem("tsp_ft", JSON.stringify({ utm_source: "news", ref: "ABCD2345", landing_path: "/", n: 3 }));
    expect(readFirstTouch()).toEqual({ attribution: { utm_source: "news", landing_path: "/" }, referralCode: "ABCD2345" });
    localStorage.setItem("tsp_ft", "not json");
    expect(readFirstTouch()).toBeNull();
    localStorage.setItem("tsp_ft", "[1]");
    expect(readFirstTouch()).toBeNull();
  });

  it("sends first touch and links events once per account", async () => {
    localStorage.setItem("tsp_ft", JSON.stringify({ utm_campaign: "launch", ref: "ABCD2345" }));
    localStorage.setItem("tsp_aid", "aid-1");
    const { client, calls } = clientWith();
    expect(await sendSignupAttribution(client, "u1")).toBe(true);
    expect(calls).toEqual([
      ["/api/me/attribution", { attribution: { utm_campaign: "launch" }, referral_code: "ABCD2345" }],
      ["/api/events/identify", { anonymous_id: "aid-1" }],
    ]);
    expect(await sendSignupAttribution(client, "u1")).toBe(false);
    expect(calls).toHaveLength(2);
    // another account in the same browser gets its own try
    expect(await sendSignupAttribution(client, "u2")).toBe(true);
  });

  it("sends nothing when the landing site stored nothing, and retries after a failure", async () => {
    const { client, calls } = clientWith();
    expect(await sendSignupAttribution(client, "u1")).toBe(false);
    expect(calls).toEqual([]);
    localStorage.setItem("tsp_aid", "aid-1");
    const failing = clientWith(500);
    expect(await sendSignupAttribution(failing.client, "u1")).toBe(false);
    expect(await sendSignupAttribution(client, "u1")).toBe(true);
    expect(calls).toEqual([["/api/events/identify", { anonymous_id: "aid-1" }]]);
  });

  it("builds the referral link on the site's home page", () => {
    expect(referralLink("https://example.com", "AB CD")).toBe("https://example.com/?ref=AB%20CD");
  });
});
