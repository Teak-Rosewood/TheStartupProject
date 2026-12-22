import { useMemo, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { useSession } from "./session";
import { useI18n } from "./i18n";
import { SsoApi, type Connection, type Domain } from "./ssoApi";
import { message, useAsync, when } from "./stories";

/** Owners and admins see an organization's single sign-on; only owners change it. */
export const canSeeSso = (role: string) => role === "owner" || role === "admin";

/**
 * An organization's own sign-in (SAML or OIDC: Okta, Microsoft Entra ID, Google Workspace):
 * the connection, its switches and the email domains it covers.
 */
export function SingleSignOn() {
  const { orgId = "" } = useParams();
  const { client, me, cfg } = useSession();
  const { t } = useI18n();
  const org = me.organizations.find((o) => o.id === orgId);
  const api = useMemo(() => new SsoApi(client, orgId), [client, orgId]);
  const conn = useAsync(() => api.get(), [api]);
  const domains = useAsync(() => api.domains(), [api]);
  if (!org) return <p>{t("common.orgNotFound")}</p>;
  if (!canSeeSso(org.role)) return <p>{t("sso.ownersSee", { org: org.name })}</p>;
  const owner = org.role === "owner";
  const reload = () => {
    conn.reload();
    domains.reload();
  };
  return (
    <section>
      <h1>{t("sso.title")}</h1>
      <p>
        {t("sso.intro", { org: org.name })} {!owner && `${t("sso.ownersChange")} `}
        <Link to={`/orgs/${orgId}`}>{t("common.backTo", { name: org.name })}</Link>
      </p>
      {conn.error && <p role="alert">{conn.error}</p>}
      {conn.data !== undefined && (
        <>
          <h2>{t("sso.provider")}</h2>
          {owner && <ProviderDetails hostedLoginUrl={cfg?.hostedLoginUrl} issuer={cfg?.issuer} />}
          {owner ? (
            <ConnectionForm api={api} conn={conn.data} onSaved={reload} />
          ) : (
            <p>{conn.data ? t("sso.configured", { protocol: conn.data.protocol.toUpperCase() }) : t("sso.notSetUp")}</p>
          )}
          {conn.data && (
            <Switches api={api} conn={conn.data} owner={owner} verified={(domains.data ?? []).some((d) => d.verified_at)} onChanged={reload} />
          )}
        </>
      )}
      <h2>{t("sso.domains")}</h2>
      <p>{t("sso.domainsIntro")}</p>
      {domains.error && <p role="alert">{domains.error}</p>}
      {domains.data && domains.data.length === 0 && <p>{t("sso.noDomains")}</p>}
      {domains.data && domains.data.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>{t("sso.domain")}</th>
              <th>{t("sso.txt")}</th>
              <th>{t("sso.state")}</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {domains.data.map((d) => (
              <DomainRow key={d.domain} d={d} api={api} owner={owner} onChanged={reload} />
            ))}
          </tbody>
        </table>
      )}
      {owner && <NewDomain api={api} onAdded={reload} />}
    </section>
  );
}

/**
 * What an owner pastes into their identity provider's app: where it sends people back (Cognito's
 * hosted login) and, for SAML, the audience it signs for (the user pool).
 */
export function providerDetails(hostedLoginUrl: string, issuer: string) {
  const base = hostedLoginUrl.replace(/\/+$/, "");
  return {
    samlAcsUrl: `${base}/saml2/idpresponse`,
    samlEntityId: `urn:amazon:cognito:sp:${issuer.replace(/\/+$/, "").split("/").pop()}`,
    oidcRedirectUri: `${base}/oauth2/idpresponse`,
  };
}

function ProviderDetails({ hostedLoginUrl, issuer }: { hostedLoginUrl?: string; issuer?: string }) {
  const { t } = useI18n();
  if (!hostedLoginUrl || !issuer) return null;
  const d = providerDetails(hostedLoginUrl, issuer);
  return (
    <details>
      <summary>{t("sso.details")}</summary>
      <dl>
        <dt>{t("sso.acs")}</dt>
        <dd><code>{d.samlAcsUrl}</code></dd>
        <dt>{t("sso.audience")}</dt>
        <dd><code>{d.samlEntityId}</code></dd>
        <dt>{t("sso.emailAttribute")}</dt>
        <dd><code>http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress</code></dd>
        <dt>{t("sso.redirect")}</dt>
        <dd><code>{d.oidcRedirectUri}</code></dd>
      </dl>
    </details>
  );
}

function ConnectionForm({ api, conn, onSaved }: { api: SsoApi; conn: Connection | null; onSaved: () => void }) {
  const [protocol, setProtocol] = useState(conn?.protocol ?? "saml");
  const [metadataUrl, setMetadataUrl] = useState(conn?.settings.metadata_url ?? "");
  const [metadataXml, setMetadataXml] = useState(conn?.settings.metadata_xml ?? "");
  const [metadataFrom, setMetadataFrom] = useState(conn?.settings.metadata_xml ? "file" : "url");
  const [issuer, setIssuer] = useState(conn?.settings.issuer ?? "");
  const [clientId, setClientId] = useState(conn?.settings.client_id ?? "");
  const [secret, setSecret] = useState("");
  const [role, setRole] = useState(conn?.default_role ?? "member");
  const [err, setErr] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const { t } = useI18n();
  const submit = async (ev: FormEvent) => {
    ev.preventDefault();
    setErr(null);
    setSaved(false);
    const settings: Record<string, string> =
      protocol === "oidc"
        ? { issuer: issuer.trim(), client_id: clientId.trim() }
        : metadataFrom === "file"
          ? { metadata_xml: metadataXml.trim() }
          : { metadata_url: metadataUrl.trim() };
    try {
      await api.save({ protocol, settings, default_role: role, client_secret: secret || null });
      setSecret("");
      setSaved(true);
      onSaved();
    } catch (e) {
      setErr(message(e));
    }
  };
  return (
    <form onSubmit={submit} aria-label={t("sso.provider")}>
      <label>
        {t("sso.protocol")}{" "}
        <select value={protocol} onChange={(e) => setProtocol(e.target.value)}>
          <option value="saml">SAML</option>
          <option value="oidc">OpenID Connect</option>
        </select>
      </label>
      {protocol === "saml" ? (
        <>
          <label>
            {t("sso.metadataFrom")}{" "}
            <select value={metadataFrom} onChange={(e) => setMetadataFrom(e.target.value)}>
              <option value="url">{t("sso.fromUrl")}</option>
              <option value="file">{t("sso.fromFile")}</option>
            </select>
          </label>
          {metadataFrom === "url" ? (
            <label>
              {t("sso.metadataUrl")}{" "}
              <input type="url" value={metadataUrl} onChange={(e) => setMetadataUrl(e.target.value)} placeholder="https://" required />
            </label>
          ) : (
            <>
              <label>
                {t("sso.metadataFile")}{" "}
                <input
                  type="file"
                  accept=".xml,application/xml,text/xml"
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) void f.text().then(setMetadataXml);
                  }}
                />
              </label>
              <label>
                {t("sso.metadataXml")}{" "}
                <textarea value={metadataXml} onChange={(e) => setMetadataXml(e.target.value)} rows={4} required />
              </label>
            </>
          )}
        </>
      ) : (
        <>
          <label>
            {t("sso.issuer")} <input type="url" value={issuer} onChange={(e) => setIssuer(e.target.value)} placeholder="https://" required />
          </label>
          <label>
            {t("sso.clientId")} <input value={clientId} onChange={(e) => setClientId(e.target.value)} required />
          </label>
          <label>
            {t("sso.clientSecret")}{" "}
            <input
              type="password"
              value={secret}
              onChange={(e) => setSecret(e.target.value)}
              autoComplete="off"
              placeholder={conn?.protocol === "oidc" ? t("sso.keepSecret") : ""}
            />
          </label>
        </>
      )}
      <label>
        {t("sso.joinAs")}{" "}
        <select value={role} onChange={(e) => setRole(e.target.value)}>
          <option value="member">{t("roleTitle.member")}</option>
          <option value="admin">{t("roleTitle.admin")}</option>
        </select>
      </label>
      <button>{conn ? t("sso.saveChanges") : t("sso.setUp")}</button>
      {saved && <p role="status">{conn?.enabled ? t("sso.saved") : t("sso.savedSwitchOn")}</p>}
      {err && <p role="alert">{err}</p>}
    </form>
  );
}

function Switches({
  api,
  conn,
  owner,
  verified,
  onChanged,
}: {
  api: SsoApi;
  conn: Connection;
  owner: boolean;
  verified: boolean;
  onChanged: () => void;
}) {
  const [err, setErr] = useState<string | null>(null);
  const { t } = useI18n();
  const change = async (body: { enabled?: boolean; required?: boolean }) => {
    setErr(null);
    try {
      await api.switch(body);
      onChanged();
    } catch (e) {
      setErr(message(e));
    }
  };
  const remove = async () => {
    if (!window.confirm(t("sso.removeConfirm"))) return;
    setErr(null);
    try {
      await api.remove();
      onChanged();
    } catch (e) {
      setErr(message(e));
    }
  };
  return (
    <div aria-label={t("sso.switches")}>
      <p>{t(conn.enabled ? (conn.required ? "sso.onRequired" : "sso.on") : conn.required ? "sso.offRequired" : "sso.off")}</p>
      {owner && (
        <p>
          <button onClick={() => change({ enabled: !conn.enabled })}>{conn.enabled ? t("sso.switchOff") : t("sso.switchOn")}</button>{" "}
          {conn.enabled && (
            <button onClick={() => change({ required: !conn.required })} disabled={!conn.required && !verified}>
              {conn.required ? t("sso.stopRequiring") : t("sso.require")}
            </button>
          )}{" "}
          <button onClick={remove}>{t("common.remove")}</button>
        </p>
      )}
      {owner && conn.enabled && !conn.required && (
        <p>{t("sso.beforeRequiring")}</p>
      )}
      {err && <p role="alert">{err}</p>}
    </div>
  );
}

function DomainRow({ d, api, owner, onChanged }: { d: Domain; api: SsoApi; owner: boolean; onChanged: () => void }) {
  const [err, setErr] = useState<string | null>(null);
  const i18n = useI18n();
  const { t } = i18n;
  const act = async (fn: () => Promise<unknown>) => {
    setErr(null);
    try {
      await fn();
      onChanged();
    } catch (e) {
      setErr(message(e));
    }
  };
  return (
    <tr>
      <td>{d.domain}</td>
      <td>
        <code>{d.record_name}</code> <code>{d.record_value}</code>
      </td>
      <td>{d.verified_at ? t("sso.verified", { when: when(d.verified_at, i18n) }) : t("sso.notVerified")}</td>
      <td>
        {owner && !d.verified_at && <button onClick={() => act(() => api.verify(d.domain))}>{t("sso.verify")}</button>}{" "}
        {owner && <button onClick={() => act(() => api.removeDomain(d.domain))}>{t("common.remove")}</button>}
        {err && <span role="alert"> {err}</span>}
      </td>
    </tr>
  );
}

function NewDomain({ api, onAdded }: { api: SsoApi; onAdded: () => void }) {
  const [domain, setDomain] = useState("");
  const { t } = useI18n();
  const [err, setErr] = useState<string | null>(null);
  const submit = async (ev: FormEvent) => {
    ev.preventDefault();
    setErr(null);
    try {
      await api.addDomain(domain.trim());
      setDomain("");
      onAdded();
    } catch (e) {
      setErr(message(e));
    }
  };
  return (
    <form onSubmit={submit} aria-label={t("sso.newDomain")}>
      <label>
        {t("sso.domain")} <input value={domain} onChange={(e) => setDomain(e.target.value)} placeholder="example.com" required />
      </label>
      <button>{t("sso.addDomain")}</button>
      {err && <p role="alert">{err}</p>}
    </form>
  );
}
