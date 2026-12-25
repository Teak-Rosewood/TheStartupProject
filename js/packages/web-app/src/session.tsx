import type { User, UserManager } from "oidc-client-ts";
import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import type { ApiClient } from "@tsp/api-client";
import { accountApi, type AccountApi, type Me } from "./account";
import { apiClient, ClientError } from "./client";
import { bearerToken, currentUser, logoutUrl } from "./auth";
import type { AppConfig } from "./config";
import { StatusLink } from "./status";
import { signInThrough } from "./companySignIn";
import { ssoRoute } from "./ssoApi";
import { I18nProvider, pickLang, rich, useI18n } from "./i18n";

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
  const [ssoRequired, setSsoRequired] = useState(false);
  /** Set when the account is scheduled for deletion: the date it happens, or "" if unknown. */
  const [deletionOn, setDeletionOn] = useState<string | null>(null);
  const { t, date } = useI18n();
  // Read the token at each call: it is renewed while the page is open.
  const client = useMemo(() => apiClient(async () => bearerToken(await currentUser(auth))), [auth]);
  const api = useMemo(() => accountApi(client), [client]);

  useEffect(() => {
    currentUser(auth).then((u) => {
      if (u) setUser(u);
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
      // The address is on a domain whose organization requires its own sign-in.
      if (e instanceof ClientError && e.type === "sso_required") return setSsoRequired(true);
      // Every account call is refused until the deletion is cancelled, so offer that here.
      if (e instanceof ClientError && e.type === "account_pending_deletion") {
        const status = await api.deletionStatus().catch(() => null);
        return setDeletionOn(status?.scheduled_for ?? "");
      }
      setError(e instanceof Error ? e.message : String(e));
    }
  };
  useEffect(() => {
    if (user) void reload();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user]);

  if (ssoRequired) {
    const viaCompany = async () => {
      const email = typeof user?.profile.email === "string" ? user.profile.email : "";
      const route = email ? await ssoRoute(client, email).catch(() => null) : null;
      await auth.removeUser();
      await signInThrough(auth, route?.provider ?? null, returnPath(window.location));
    };
    return (
      <p role="alert">
        {t("session.companyRequired")}{" "}
        <button onClick={() => void viaCompany()}>{t("companySignIn.title")}</button>
      </p>
    );
  }
  if (deletionOn !== null && !error) {
    const keepAccount = async () => {
      try {
        await api.cancelDelete();
        setDeletionOn(null);
        await reload();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    };
    const leave = async () => {
      await auth.removeUser();
      window.location.assign(logoutUrl(cfg));
    };
    return (
      <p role="alert">
        {t("settings.deletionScheduled", { date: deletionOn ? date(deletionOn) : "" })}{" "}
        <button onClick={() => void keepAccount()}>{t("settings.cancelDeletion")}</button>{" "}
        <button onClick={() => void leave()}>{t("app.signOut")}</button>
      </p>
    );
  }
  if (error)
    return (
      <p role="alert">
        {t("session.loadError", { error })}
        {cfg.statusUrl && (
          <>
            {" "}
            {rich(t("session.checkStatus"), {
              link: <StatusLink url={cfg.statusUrl}>{t("session.statusPage")}</StatusLink>,
            })}
          </>
        )}
      </p>
    );
  if (!user || !me) return <p>{t("common.loading")}</p>;
  const signOut = async () => {
    await auth.removeUser();
    window.location.assign(logoutUrl(cfg));
  };
  return (
    <Ctx.Provider value={{ cfg, api, client, me, reload, signOut }}>
      <I18nProvider lang={pickLang(me.language)}>{children}</I18nProvider>
    </Ctx.Provider>
  );
}
