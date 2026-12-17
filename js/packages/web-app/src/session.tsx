import type { User, UserManager } from "oidc-client-ts";
import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import type { ApiClient } from "@tsp/api-client";
import { accountApi, type AccountApi, type Me } from "./account";
import { apiClient, ClientError } from "./client";
import { bearerToken, logoutUrl } from "./auth";
import type { AppConfig } from "./config";
import { StatusLink } from "./status";

interface Session {
  cfg: AppConfig;
  /** Account, billing and settings calls (see account.ts). */
  api: AccountApi;
  /** The generated, schema-checked client every screen calls through (see client.ts). */
  client: ApiClient;
  me: Me;
  reload: () => Promise<void>;
  signOut: () => Promise<void>;
}

const Ctx = createContext<Session | null>(null);

/** Where to come back to after sign-in, inside the app, with the query string kept. */
export const returnPath = (loc: { pathname: string; search: string }) =>
  (loc.pathname.replace(/^\/app/, "") || "/") + loc.search;
export const useSession = () => {
  const s = useContext(Ctx);
  if (!s) throw new Error("useSession outside <SessionProvider>");
  return s;
};

/** Signs the visitor in (redirecting to the hosted login when needed), then loads /me. */
export function SessionProvider({ cfg, auth, children }: { cfg: AppConfig; auth: UserManager; children: ReactNode }) {
  const [user, setUser] = useState<User | null | undefined>(undefined);
  const [me, setMe] = useState<Me | null>(null);
  const [error, setError] = useState<string | null>(null);
  const client = useMemo(() => apiClient(() => bearerToken(user)), [user]);
  const api = useMemo(() => accountApi(client), [client]);

  useEffect(() => {
    auth.getUser().then((u) => {
      if (u && !u.expired) setUser(u);
      else {
        setUser(null);
        // Keep the query string: an invite link carries its token there.
        void auth.signinRedirect({ state: returnPath(window.location) });
      }
    });
  }, [auth]);

  const reload = async () => {
    try {
      setMe(await api.me());
    } catch (e) {
      if (e instanceof ClientError && e.status === 401) await auth.removeUser();
      setError(e instanceof Error ? e.message : String(e));
    }
  };
  useEffect(() => {
    if (user) void reload();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user]);

  if (error)
    return (
      <p role="alert">
        Could not load your account: {error}
        {cfg.statusUrl && (
          <>
            {" "}
            If this keeps happening, check our <StatusLink url={cfg.statusUrl}>status page</StatusLink>.
          </>
        )}
      </p>
    );
  if (!user || !me) return <p>Loading…</p>;
  const signOut = async () => {
    await auth.removeUser();
    window.location.assign(logoutUrl(cfg));
  };
  return <Ctx.Provider value={{ cfg, api, client, me, reload, signOut }}>{children}</Ctx.Provider>;
}
