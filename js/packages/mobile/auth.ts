import Constants from "expo-constants";
import * as AuthSession from "expo-auth-session";
import * as SecureStore from "expo-secure-store";
import * as WebBrowser from "expo-web-browser";
import { request, type Method, type Tokens } from "./session";

export { Refused, SignedOut } from "./session";

WebBrowser.maybeCompleteAuthSession();
const extra = Constants.expoConfig!.extra as Record<string, string>;
// Two keys, because secure storage limits the size of one value on some phones.
const ACCESS = "tsp.access_token";
const REFRESH = "tsp.refresh_token";

async function load(): Promise<Tokens | null> {
  const access = await SecureStore.getItemAsync(ACCESS);
  return access ? { access, refresh: await SecureStore.getItemAsync(REFRESH) } : null;
}

async function save(tokens: Tokens | null): Promise<void> {
  if (tokens) await SecureStore.setItemAsync(ACCESS, tokens.access);
  else await SecureStore.deleteItemAsync(ACCESS);
  if (tokens?.refresh) await SecureStore.setItemAsync(REFRESH, tokens.refresh);
  else await SecureStore.deleteItemAsync(REFRESH);
}

async function refresh(refreshToken: string): Promise<Tokens | null> {
  const discovery = await AuthSession.fetchDiscoveryAsync(extra.issuer);
  try {
    const next = await AuthSession.refreshAsync({ clientId: extra.clientId, refreshToken }, discovery);
    // Cognito keeps the same refresh token and does not send it again.
    return { access: next.accessToken, refresh: next.refreshToken ?? refreshToken };
  } catch (e) {
    if (e instanceof AuthSession.TokenError) return null;
    throw e;
  }
}

/** Authorization-code flow with PKCE against the same Cognito pool as the web app (use the mobile app client). */
export function useSignIn() {
  const discovery = AuthSession.useAutoDiscovery(extra.issuer);
  // the callback URL the stack registers on the mobile app client
  const redirectUri = AuthSession.makeRedirectUri({ scheme: "tspapp", path: "auth/callback" });
  const [authRequest, , prompt] = AuthSession.useAuthRequest(
    { clientId: extra.clientId, redirectUri, scopes: ["openid", "email", "profile"], usePKCE: true },
    discovery,
  );
  return async (): Promise<boolean> => {
    const res = await prompt();
    if (res.type !== "success" || !discovery || !authRequest) return false;
    const tokens = await AuthSession.exchangeCodeAsync(
      { clientId: extra.clientId, code: res.params.code, redirectUri, extraParams: { code_verifier: authRequest.codeVerifier! } },
      discovery,
    );
    await save({ access: tokens.accessToken, refresh: tokens.refreshToken ?? null });
    return true;
  };
}

export const signedIn = async () => (await load()) !== null;
export const signOut = () => save(null);

export const api = <T,>(path: string, method: Method = "GET") =>
  request<T>(
    {
      load,
      save,
      refresh,
      send: (p, token, m) => fetch(`${extra.apiBase}${p}`, { method: m, headers: { Authorization: `Bearer ${token}` } }),
    },
    path,
    method,
  );
