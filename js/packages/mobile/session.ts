/** Keeps a signed-in session going. No Expo imports, so it can be exercised on its own. */
export interface Tokens { access: string; refresh: string | null }

export interface Deps {
  load(): Promise<Tokens | null>;
  save(tokens: Tokens | null): Promise<void>;
  /** A new pair for a refresh token, or null when the provider refuses it. Throws if it can't be reached. */
  refresh(refreshToken: string): Promise<Tokens | null>;
  get(path: string, accessToken: string): Promise<{ status: number; json(): Promise<unknown> }>;
}

export class SignedOut extends Error {}

/** GET as the signed-in person, renewing an expired access token once. */
export async function request<T>(deps: Deps, path: string): Promise<T> {
  let tokens = await deps.load();
  if (!tokens) throw new SignedOut();
  let res = await deps.get(path, tokens.access);
  if (res.status === 401) {
    const next = tokens.refresh ? await deps.refresh(tokens.refresh) : null;
    await deps.save(next);
    if (!next) throw new SignedOut();
    res = await deps.get(path, next.access);
  }
  if (res.status < 200 || res.status >= 300) throw new Error(`HTTP ${res.status}`);
  return (await res.json()) as T;
}
