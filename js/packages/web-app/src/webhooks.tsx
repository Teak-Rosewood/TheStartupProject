import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { useSession } from "./session";
import { rich, useI18n } from "./i18n";
import { message, useAsync, when } from "./stories";
import { WebhooksApi, type Delivery, type Endpoint } from "./webhooksApi";

/** Owners and admins manage an organization's webhooks. */
export const canManageWebhooks = (role: string) => role === "owner" || role === "admin";

const STATUSES = ["pending", "delivered", "failed"] as const;

function useWebhooks() {
  const { orgId = "" } = useParams();
  const { client, me } = useSession();
  const org = me.organizations.find((o) => o.id === orgId);
  const api = useMemo(() => new WebhooksApi(client, orgId), [client, orgId]);
  return { orgId, api, org };
}

/**
 * An organization's webhook endpoints and its latest deliveries. Secrets are shown once, when an
 * endpoint is added or its secret rotated.
 */
export function Webhooks() {
  const { orgId, api, org } = useWebhooks();
  const endpoints = useAsync(() => api.list(), [api]);
  const [version, setVersion] = useState(0);
  const [secret, setSecret] = useState<{ url: string; secret: string } | null>(null);
  const { t } = useI18n();
  if (!org) return <p>{t("common.orgNotFound")}</p>;
  if (!canManageWebhooks(org.role)) return <p>{t("webhooks.ownersOnly", { org: org.name })}</p>;
  const reload = () => {
    endpoints.reload();
    setVersion((v) => v + 1);
  };
  return (
    <section>
      <h1>{t("webhooks.title")}</h1>
      <p>
        {rich(t("webhooks.intro", { org: org.name }), { header: <code>Webhook-Signature</code> })}{" "}
        <Link to={`/orgs/${orgId}`}>{t("common.backTo", { name: org.name })}</Link>
      </p>
      {secret && (
        <p role="status">
          {t("webhooks.copySecret", { url: secret.url })} <code>{secret.secret}</code>{" "}
          <button onClick={() => setSecret(null)}>{t("webhooks.done")}</button>
        </p>
      )}
      <h2>{t("webhooks.endpoints")}</h2>
      {endpoints.error && <p role="alert">{endpoints.error}</p>}
      {endpoints.data && endpoints.data.length === 0 && <p>{t("webhooks.noEndpoints")}</p>}
      {endpoints.data && endpoints.data.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>{t("webhooks.url")}</th>
              <th>{t("webhooks.events")}</th>
              <th>{t("webhooks.secret")}</th>
              <th>{t("webhooks.state")}</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {endpoints.data.map((ep) => (
              <EndpointRow key={ep.id} ep={ep} api={api} onChanged={reload} onSecret={setSecret} />
            ))}
          </tbody>
        </table>
      )}
      <NewEndpoint api={api} onAdded={(url, s) => { setSecret({ url, secret: s }); reload(); }} />
      <h2>{t("webhooks.latest")}</h2>
      <DeliveryLog api={api} endpoints={endpoints.data ?? []} version={version} />
    </section>
  );
}

const PAGE = 50;

/** Deliveries, newest first, filtered by endpoint and status, with older pages on request. */
function DeliveryLog({ api, endpoints, version }: { api: WebhooksApi; endpoints: Endpoint[]; version: number }) {
  const [endpointId, setEndpointId] = useState("");
  const [status, setStatus] = useState("");
  const [rows, setRows] = useState<Delivery[] | null>(null);
  const [more, setMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const { t, label } = useI18n();
  const latest = useRef(0); // an answer that a newer request has overtaken is dropped

  const load = useCallback(
    async (before?: string) => {
      setError(null);
      const mine = ++latest.current;
      try {
        const page = await api.deliveries({ endpointId, status, before }, PAGE);
        if (mine !== latest.current) return;
        setRows((old) => (before ? [...(old ?? []), ...page] : page));
        setMore(page.length === PAGE);
      } catch (e) {
        if (mine === latest.current) setError(message(e));
      }
    },
    [api, endpointId, status],
  );
  useEffect(() => {
    void load();
  }, [load, version, tick]);
  const refresh = () => setTick((n) => n + 1);

  return (
    <>
      <label>
        {t("webhooks.endpoint")}{" "}
        <select value={endpointId} onChange={(e) => setEndpointId(e.target.value)}>
          <option value="">{t("common.all")}</option>
          {endpoints.map((ep) => (
            <option key={ep.id} value={ep.id}>
              {ep.url}
            </option>
          ))}
        </select>
      </label>{" "}
      <label>
        {t("webhooks.status")}{" "}
        <select value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="">{t("common.all")}</option>
          {STATUSES.map((s) => (
            <option key={s} value={s}>
              {label("deliveryStatus", s)}
            </option>
          ))}
        </select>
      </label>{" "}
      <button onClick={refresh}>{t("webhooks.refresh")}</button>
      {error && <p role="alert">{error}</p>}
      {rows && rows.length === 0 && <p>{endpointId || status ? t("webhooks.noMatch") : t("webhooks.nothingSent")}</p>}
      {rows && rows.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>{t("webhooks.event")}</th>
              <th>{t("webhooks.sentTo")}</th>
              <th>{t("webhooks.status")}</th>
              <th>{t("webhooks.attempts")}</th>
              <th>{t("webhooks.lastError")}</th>
              <th>{t("webhooks.created")}</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {rows.map((d) => (
              <DeliveryRow key={d.id} d={d} api={api} endpoints={endpoints} onResent={refresh} />
            ))}
          </tbody>
        </table>
      )}
      {more && rows && <button onClick={() => void load(rows[rows.length - 1].id)}>{t("webhooks.older")}</button>}
    </>
  );
}

function EndpointRow({
  ep,
  api,
  onChanged,
  onSecret,
}: {
  ep: Endpoint;
  api: WebhooksApi;
  onChanged: () => void;
  onSecret: (s: { url: string; secret: string }) => void;
}) {
  const [asking, setAsking] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const i18n = useI18n();
  const { t } = i18n;
  const run = (fn: () => Promise<void>) => async () => {
    setErr(null);
    setNote(null);
    try {
      await fn();
    } catch (e) {
      setErr(message(e));
    }
  };
  return (
    <tr>
      <td>
        <code>{ep.url}</code>
        {ep.description && <div>{ep.description}</div>}
      </td>
      <td>{ep.events.includes("*") ? t("webhooks.allEvents") : ep.events.join(", ")}</td>
      <td>…{ep.secret_hint}</td>
      <td>
        {ep.disabled_at ? (
          <>
            {t("webhooks.turnedOff", { when: when(ep.disabled_at, i18n) })}
            {ep.disabled_reason && <div>{ep.disabled_reason}</div>}
          </>
        ) : (
          t("webhooks.on")
        )}
      </td>
      <td>
        <button onClick={run(async () => { await api.test(ep.id); setNote(t("webhooks.testQueued")); onChanged(); })}>
          {t("webhooks.sendTest")}
        </button>{" "}
        <button onClick={run(async () => { onSecret({ url: ep.url, secret: await api.rotate(ep.id) }); onChanged(); })}>
          {t("webhooks.rotate")}
        </button>{" "}
        <button onClick={run(async () => { await api.setEnabled(ep.id, !!ep.disabled_at); onChanged(); })}>
          {ep.disabled_at ? t("webhooks.turnOn") : t("webhooks.turnOff")}
        </button>{" "}
        {asking ? (
          <>
            {t("webhooks.removeAsk")}{" "}
            <button onClick={run(async () => { await api.remove(ep.id); onChanged(); })}>{t("common.remove")}</button>{" "}
            <button onClick={() => setAsking(false)}>{t("common.keep")}</button>
          </>
        ) : (
          <button onClick={() => setAsking(true)}>{t("common.removeAsk")}</button>
        )}
        {note && <span role="status"> {note}</span>}
        {err && <span role="alert"> {err}</span>}
      </td>
    </tr>
  );
}

function NewEndpoint({ api, onAdded }: { api: WebhooksApi; onAdded: (url: string, secret: string) => void }) {
  const offered = useAsync(() => api.events(), [api]);
  const [url, setUrl] = useState("");
  const [description, setDescription] = useState("");
  const [all, setAll] = useState(true);
  const [picked, setPicked] = useState<string[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const { t } = useI18n();
  const events = (offered.data ?? []).filter((e) => e !== "webhook.test");
  const toggle = (e: string) => setPicked((p) => (p.includes(e) ? p.filter((x) => x !== e) : [...p, e]));
  const submit = async (ev: FormEvent) => {
    ev.preventDefault();
    setErr(null);
    if (!all && picked.length === 0) {
      setErr(t("webhooks.pickEvent"));
      return;
    }
    try {
      const made = await api.add(url.trim(), all ? ["*"] : picked, description.trim());
      onAdded(made.url, made.secret);
      setUrl("");
      setDescription("");
      setPicked([]);
      setAll(true);
    } catch (e) {
      setErr(message(e));
    }
  };
  return (
    <form onSubmit={submit} aria-label={t("webhooks.newForm")}>
      <h3>{t("webhooks.add")}</h3>
      <label>
        {t("webhooks.url")} <input type="url" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://" required />
      </label>
      <label>
        {t("webhooks.description")} <input value={description} onChange={(e) => setDescription(e.target.value)} maxLength={200} />
      </label>
      <fieldset>
        <legend>{t("webhooks.events")}</legend>
        <label>
          <input type="checkbox" checked={all} onChange={() => setAll(!all)} /> {t("webhooks.allEvents")}
        </label>
        {!all &&
          events.map((e) => (
            <label key={e}>
              <input type="checkbox" checked={picked.includes(e)} onChange={() => toggle(e)} /> {e}
            </label>
          ))}
      </fieldset>
      <button>{t("webhooks.addButton")}</button>
      {err && <p role="alert">{err}</p>}
    </form>
  );
}

function DeliveryRow({
  d,
  api,
  endpoints,
  onResent,
}: {
  d: Delivery;
  api: WebhooksApi;
  endpoints: Endpoint[];
  onResent: () => void;
}) {
  const [err, setErr] = useState<string | null>(null);
  const i18n = useI18n();
  const { t, label } = i18n;
  const target = endpoints.find((e) => e.id === d.endpoint_id)?.url ?? t("webhooks.removed");
  const resend = async () => {
    setErr(null);
    try {
      await api.resend(d.id);
      onResent();
    } catch (e) {
      setErr(message(e));
    }
  };
  return (
    <tr>
      <td>{d.event}</td>
      <td>{target}</td>
      <td>{label("deliveryStatus", d.status)}</td>
      <td>{d.attempts}</td>
      <td>{d.last_error ?? ""}</td>
      <td>{when(d.created_at, i18n)}</td>
      <td>
        {d.status === "failed" && <button onClick={resend}>{t("webhooks.resend")}</button>}
        {err && <span role="alert"> {err}</span>}
      </td>
    </tr>
  );
}
