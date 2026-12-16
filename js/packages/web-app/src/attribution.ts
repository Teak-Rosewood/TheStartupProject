import { unwrap, type ApiClient } from "@tsp/api-client";

/** Keys the landing site writes, with analytics consent, on the same origin (see landing/src/scripts/track.ts). */
export const FIRST_TOUCH_KEY = "tsp_ft";
export const ANONYMOUS_ID_KEY = "tsp_aid";
const sentKey = (sub: string) => `tsp:attribution-sent:${sub}`;

export type FirstTouch = { attribution: Record<string, string>; referralCode: string | null };

/** What the landing site remembered about this visitor's first visit, or null when it stored nothing. */
export function readFirstTouch(store: Storage = localStorage): FirstTouch | null {
  try {
    const raw = store.getItem(FIRST_TOUCH_KEY);
    if (!raw) return null;
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return null;
    const attribution: Record<string, string> = {};
    let referralCode: string | null = null;
    for (const [k, v] of Object.entries(parsed as Record<string, unknown>)) {
      if (typeof v !== "string" || !v) continue;
      if (k === "ref") referralCode = v.slice(0, 16);
      else attribution[k] = v;
    }
    return { attribution, referralCode };
  } catch {
    return null;
  }
}

/**
 * Sends the landing site's first touch and referral code, and links its anonymous events to this
 * account, once per account in this browser. The API only keeps them for a new account. Nothing
 * is sent when the landing site stored nothing, and a failure is left to retry on the next visit.
 */
export async function sendSignupAttribution(client: ApiClient, sub: string, store: Storage = localStorage): Promise<boolean> {
  try {
    if (store.getItem(sentKey(sub))) return false;
    const touch = readFirstTouch(store);
    const aid = store.getItem(ANONYMOUS_ID_KEY);
    if (!touch && !aid) return false;
    if (touch) {
      await unwrap(
        client.POST("/api/me/attribution", {
          body: { attribution: touch.attribution, referral_code: touch.referralCode },
        }),
      );
    }
    if (aid) await unwrap(client.POST("/api/events/identify", { body: { anonymous_id: aid } }));
    store.setItem(sentKey(sub), "1");
    return true;
  } catch {
    return false; // never in the person's way
  }
}

/** The link a person shares: the site's home page with their code. */
export const referralLink = (origin: string, code: string) => `${origin}/?ref=${encodeURIComponent(code)}`;
