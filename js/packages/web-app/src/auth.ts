import { UserManager, WebStorageStateStore, type User } from "oidc-client-ts";
import type { AppConfig } from "./config";

/** Authorization-code flow with PKCE against the Cognito user pool. Tokens stay in sessionStorage. */
export function createAuth(cfg: AppConfig): UserManager {
  const origin = window.location.origin;
  return new UserManager({
    authority: cfg.issuer,
    client_id: cfg.clientId,
    redirect_uri: `${origin}/app/callback`,
    post_logout_redirect_uri: `${origin}/app/`,
    response_type: "code",
    scope: "openid email profile",
    userStore: new WebStorageStateStore({ store: window.sessionStorage }),
    automaticSilentRenew: false,
    // Cognito has no end_session_endpoint in its discovery document; sign-out is built by hand below.
    metadataSeed: { end_session_endpoint: `${cfg.hostedLoginUrl}/logout` },
  });
}

const RENEW_BEFORE_SECONDS = 60;
const renewing = new WeakMap<UserManager, Promise<User | null>>();

/**
 * The signed-in person, with tokens that are still good. They last an hour and the refresh token far
 * longer, so ones that have run out (or are about to) are renewed here, without leaving the page.
 * Null when nobody is signed in or the sign-in can no longer be renewed.
 */
export async function currentUser(auth: UserManager): Promise<User | null> {
  const user = await auth.getUser();
  if (!user || (!user.expired && (user.expires_in ?? Infinity) > RENEW_BEFORE_SECONDS)) return user;
  if (!user.refresh_token) return user.expired ? null : user;
  let pending = renewing.get(auth);
  if (!pending) {
    // One renewal however many calls are waiting. If it fails, keep tokens that have not run out yet.
    pending = auth
      .signinSilent()
      .catch(() => (user.expired ? null : user))
      .finally(() => renewing.delete(auth));
    renewing.set(auth, pending);
  }
  return pending;
}

export function logoutUrl(cfg: AppConfig): string {
  const q = new URLSearchParams({ client_id: cfg.clientId, logout_uri: `${window.location.origin}/app/` });
  return `${cfg.hostedLoginUrl}/logout?${q}`;
}

/** The token the app sends to the API as its bearer. Cognito's ID token carries the user's verified
 *  email; its access token does not, and without an email the API cannot accept an invitation or
 *  name the buyer at checkout. The API accepts either for this app client. */
export function bearerToken(user: Pick<User, "id_token" | "access_token"> | null | undefined): string | undefined {
  return user?.id_token || user?.access_token || undefined;
}
