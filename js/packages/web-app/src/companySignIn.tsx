import type { UserManager } from "oidc-client-ts";
import { useState, type FormEvent } from "react";
import type { ApiClient } from "@tsp/api-client";
import { ssoRoute } from "./ssoApi";
import { useI18n } from "./i18n";

/** Sends the hosted login straight to a company's identity provider (Cognito's `identity_provider`). */
export function signInThrough(auth: UserManager, provider: string | null, state = "/"): Promise<void> {
  return auth.signinRedirect({
    state,
    ...(provider ? { extraQueryParams: { identity_provider: provider } } : {}),
  });
}

/**
 * Email-first sign-in: people type their work address and go to their company's sign-in when it has
 * one, or to the usual sign-in when it doesn't. Lives at /app/company-sign-in, outside the session.
 */
export function CompanySignIn({ auth, client }: { auth: UserManager; client: ApiClient }) {
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [none, setNone] = useState(false);
  const { t } = useI18n();

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setNone(false);
    try {
      const route = await ssoRoute(client, email.trim());
      if (route.provider) await signInThrough(auth, route.provider);
      else setNone(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <main>
      <h1>{t("companySignIn.title")}</h1>
      <form onSubmit={submit}>
        <label>
          {t("companySignIn.email")} <input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
        </label>{" "}
        <button type="submit" disabled={busy}>
          {t("companySignIn.continue")}
        </button>
      </form>
      {error && <p role="alert">{error}</p>}
      {none && (
        <p>
          {t("companySignIn.none")}{" "}
          <button onClick={() => void signInThrough(auth, null)}>{t("companySignIn.usual")}</button>
        </p>
      )}
    </main>
  );
}
