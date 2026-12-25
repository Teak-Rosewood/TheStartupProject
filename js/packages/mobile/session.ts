/** Keeps a signed-in session going. No Expo imports, so it can be exercised on its own. */
export interface Tokens { access: string; refresh: string | null }

export interface Deps {
  load(): Promise<Tokens | null>;
  save(tokens: Tokens | null): Promise<void>;
  /** A new pair for a refresh token, or null when the provider refuses it. Throws if it can't be reached. */
  refresh(refreshToken: string): Promise<Tokens | null>;
  send(path: string, accessToken: string, method: Method): Promise<{ status: number; json(): Promise<unknown> }>;
}

export type Method = "GET" | "POST";

export class SignedOut extends Error {}

/** The API said no. `type` is its error code, such as "account_pending_deletion". */
export class Refused extends Error {
  constructor(public status: number, public type: string, message: string) {
    super(message);
  }
}

async function refusal(res: { status: number; json(): Promise<unknown> }): Promise<Refused> {
  const body = (await res.json().catch(() => null)) as { detail?: unknown; error?: unknown } | null;
  const e = (body?.error ?? body?.detail ?? {}) as { type?: string; message?: string };
  return new Refused(res.status, e.type ?? "http_error", e.message ?? `HTTP ${res.status}`);
}

/** Calls the API as the signed-in person, renewing an expired access token once. */
export async function request<T>(deps: Deps, path: string, method: Method = "GET"): Promise<T> {
  let tokens = await deps.load();
  if (!tokens) throw new SignedOut();
  let res = await deps.send(path, tokens.access, method);
  if (res.status === 401) {
    const next = tokens.refresh ? await deps.refresh(tokens.refresh) : null;
    await deps.save(next);
    if (!next) throw new SignedOut();
    res = await deps.send(path, next.access, method);
  }
  if (res.status < 200 || res.status >= 300) throw await refusal(res);
  return (await res.json()) as T;
}
