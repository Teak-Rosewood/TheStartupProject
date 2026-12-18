import { useMemo, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { useSession } from "./session";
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
  const org = me.organizations.find((o) => o.id === orgId);
  const api = useMemo(() => new SsoApi(client, orgId), [client, orgId]);
  const conn = useAsync(() => api.get(), [api]);
  const domains = useAsync(() => api.domains(), [api]);
  if (!org) return <p>Organization not found.</p>;
  if (!canSeeSso(org.role)) return <p>Only owners and admins of {org.name} see single sign-on.</p>;
  const owner = org.role === "owner";
  const reload = () => {
    conn.reload();
    domains.reload();
  };
  return (
    <section>
      <h1>Single sign-on</h1>
      <p>
        People with an address on {org.name}'s own email domains sign in through your identity provider and join{" "}
        {org.name} the first time they do. {!owner && "Only owners change these settings. "}
        <Link to={`/orgs/${orgId}`}>Back to {org.name}</Link>
      </p>
      {conn.error && <p role="alert">{conn.error}</p>}
      {conn.data !== undefined && (
        <>
          <h2>Identity provider</h2>
          {owner && <ProviderDetails hostedLoginUrl={cfg?.hostedLoginUrl} issuer={cfg?.issuer} />}
          {owner ? (
            <ConnectionForm api={api} conn={conn.data} onSaved={reload} />
          ) : (
            <p>{conn.data ? `${conn.data.protocol.toUpperCase()}, set up` : "Not set up."}</p>
          )}
          {conn.data && (
            <Switches api={api} conn={conn.data} owner={owner} verified={(domains.data ?? []).some((d) => d.verified_at)} onChanged={reload} />
          )}
        </>
      )}
      <h2>Email domains</h2>
      <p>
        Prove each domain with a DNS TXT record. A domain counts once it is verified, and belongs to one organization.
      </p>
      {domains.error && <p role="alert">{domains.error}</p>}
      {domains.data && domains.data.length === 0 && <p>No domains yet.</p>}
      {domains.data && domains.data.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>Domain</th>
              <th>TXT record</th>
              <th>State</th>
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
  if (!hostedLoginUrl || !issuer) return null;
  const d = providerDetails(hostedLoginUrl, issuer);
  return (
    <details>
      <summary>Details for your identity provider</summary>
      <dl>
        <dt>SAML single sign-on URL (ACS)</dt>
        <dd><code>{d.samlAcsUrl}</code></dd>
        <dt>SAML audience (entity ID)</dt>
        <dd><code>{d.samlEntityId}</code></dd>
        <dt>SAML email attribute</dt>
        <dd><code>http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress</code></dd>
        <dt>OIDC redirect URI</dt>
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
    <form onSubmit={submit} aria-label="Identity provider">
      <label>
        Protocol{" "}
        <select value={protocol} onChange={(e) => setProtocol(e.target.value)}>
          <option value="saml">SAML</option>
          <option value="oidc">OpenID Connect</option>
        </select>
      </label>
      {protocol === "saml" ? (
        <>
          <label>
            Metadata from{" "}
            <select value={metadataFrom} onChange={(e) => setMetadataFrom(e.target.value)}>
              <option value="url">A URL</option>
              <option value="file">A file</option>
            </select>
          </label>
          {metadataFrom === "url" ? (
            <label>
              Metadata URL{" "}
              <input type="url" value={metadataUrl} onChange={(e) => setMetadataUrl(e.target.value)} placeholder="https://" required />
            </label>
          ) : (
            <>
              <label>
                Metadata file{" "}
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
                Metadata XML{" "}
                <textarea value={metadataXml} onChange={(e) => setMetadataXml(e.target.value)} rows={4} required />
              </label>
            </>
          )}
        </>
      ) : (
        <>
          <label>
            Issuer <input type="url" value={issuer} onChange={(e) => setIssuer(e.target.value)} placeholder="https://" required />
          </label>
          <label>
            Client ID <input value={clientId} onChange={(e) => setClientId(e.target.value)} required />
          </label>
          <label>
            Client secret{" "}
            <input
              type="password"
              value={secret}
              onChange={(e) => setSecret(e.target.value)}
              autoComplete="off"
              placeholder={conn?.protocol === "oidc" ? "Leave empty to keep the current one" : ""}
            />
          </label>
        </>
      )}
      <label>
        People join as{" "}
        <select value={role} onChange={(e) => setRole(e.target.value)}>
          <option value="member">Member</option>
          <option value="admin">Admin</option>
        </select>
      </label>
      <button>{conn ? "Save changes" : "Set up"}</button>
      {saved && <p role="status">Saved.{conn?.enabled ? "" : " Switch it on when your domain is verified."}</p>}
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
    if (!window.confirm("Remove the identity provider? People on your domains go back to the usual sign-in.")) return;
    setErr(null);
    try {
      await api.remove();
      onChanged();
    } catch (e) {
      setErr(message(e));
    }
  };
  return (
    <div aria-label="Switches">
      <p>
        {conn.enabled ? "On" : "Off"}
        {conn.required ? ", and required for your domains" : ""}.
      </p>
      {owner && (
        <p>
          <button onClick={() => change({ enabled: !conn.enabled })}>{conn.enabled ? "Switch off" : "Switch on"}</button>{" "}
          {conn.enabled && (
            <button onClick={() => change({ required: !conn.required })} disabled={!conn.required && !verified}>
              {conn.required ? "Stop requiring it" : "Require it"}
            </button>
          )}{" "}
          <button onClick={remove}>Remove</button>
        </p>
      )}
      {owner && conn.enabled && !conn.required && (
        <p>
          Before requiring it, sign in through your identity provider once yourself, so a mistake in its setup
          cannot lock you out.
        </p>
      )}
      {err && <p role="alert">{err}</p>}
    </div>
  );
}

function DomainRow({ d, api, owner, onChanged }: { d: Domain; api: SsoApi; owner: boolean; onChanged: () => void }) {
  const [err, setErr] = useState<string | null>(null);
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
      <td>{d.verified_at ? `Verified ${when(d.verified_at)}` : "Not verified"}</td>
      <td>
        {owner && !d.verified_at && <button onClick={() => act(() => api.verify(d.domain))}>Verify</button>}{" "}
        {owner && <button onClick={() => act(() => api.removeDomain(d.domain))}>Remove</button>}
        {err && <span role="alert"> {err}</span>}
      </td>
    </tr>
  );
}

function NewDomain({ api, onAdded }: { api: SsoApi; onAdded: () => void }) {
  const [domain, setDomain] = useState("");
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
    <form onSubmit={submit} aria-label="New domain">
      <label>
        Domain <input value={domain} onChange={(e) => setDomain(e.target.value)} placeholder="example.com" required />
      </label>
      <button>Add domain</button>
      {err && <p role="alert">{err}</p>}
    </form>
  );
}
