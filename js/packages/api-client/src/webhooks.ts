/**
 * Check the signature on a webhook the kit's API sent to your endpoint (`tsp.notify.Webhooks`).
 * Uses Web Crypto only, so it runs in Node 20+, browsers, Deno and edge runtimes.
 *
 *     const event = await readWebhookEvent(secret, req.headers.get("Webhook-Signature"), await req.text());
 *     if (!event) return new Response("bad signature", { status: 400 });
 *
 * Pass the body exactly as received: parsing and re-serialising JSON changes the bytes and the
 * signature no longer matches.
 */

/** The body of every delivery. `id` is the event id, also sent as `Webhook-Id`: de-duplicate on it. */
export interface WebhookEvent<T = Record<string, unknown>> {
  id: string;
  type: string;
  created_at: string;
  org_id: string;
  data: T;
}

export interface VerifyOptions {
  /** Seconds a timestamp may be off from now before the delivery is refused (default 300). */
  tolerance?: number;
  /** Current time in seconds, for tests. */
  now?: number;
}

const encoder = new TextEncoder();

async function hmacHex(secret: string, message: Uint8Array): Promise<string> {
  const key = await crypto.subtle.importKey("raw", encoder.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, [
    "sign",
  ]);
  const mac = new Uint8Array(await crypto.subtle.sign("HMAC", key, message as BufferSource));
  return Array.from(mac, (b) => b.toString(16).padStart(2, "0")).join("");
}

function sameText(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

/**
 * True when `header` (`Webhook-Signature: t=<unix time>,v1=<hex>[,v1=<hex>]`) carries an
 * HMAC-SHA256 of `${t}.${body}` by one of the secrets, and `t` is within the tolerance of now,
 * which stops old deliveries being replayed. Pass the old and new secret for the day after a
 * rotation.
 */
export async function verifyWebhookSignature(
  secret: string | readonly string[],
  header: string | null | undefined,
  body: string | Uint8Array,
  options: VerifyOptions = {},
): Promise<boolean> {
  if (!header) return false;
  let ts: number | undefined;
  const sigs: string[] = [];
  for (const part of header.split(",")) {
    const [k, v = ""] = part.trim().split("=", 2);
    if (k === "t" && /^\d+$/.test(v)) ts = Number(v);
    else if (k === "v1" && v) sigs.push(v.toLowerCase());
  }
  if (ts === undefined || sigs.length === 0) return false;
  const now = options.now ?? Date.now() / 1000;
  if (Math.abs(now - ts) > (options.tolerance ?? 300)) return false;
  const bytes = typeof body === "string" ? encoder.encode(body) : body;
  const prefix = encoder.encode(`${ts}.`);
  const message = new Uint8Array(prefix.length + bytes.length);
  message.set(prefix);
  message.set(bytes, prefix.length);
  const keys = typeof secret === "string" ? [secret] : secret;
  let ok = false;
  for (const key of keys) {
    const expected = await hmacHex(key, message);
    for (const sig of sigs) ok = sameText(sig, expected) || ok; // check every pair: no early exit
  }
  return ok;
}

/** Verify a delivery and return its parsed body, or `null` when the signature or the body is not valid. */
export async function readWebhookEvent<T = Record<string, unknown>>(
  secret: string | readonly string[],
  header: string | null | undefined,
  body: string | Uint8Array,
  options: VerifyOptions = {},
): Promise<WebhookEvent<T> | null> {
  if (!(await verifyWebhookSignature(secret, header, body, options))) return null;
  try {
    const event = JSON.parse(typeof body === "string" ? body : new TextDecoder().decode(body)) as WebhookEvent<T>;
    return event && typeof event.id === "string" && typeof event.type === "string" ? event : null;
  } catch {
    return null;
  }
}
