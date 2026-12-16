import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { useSession } from "./session";
import { message, useAsync, when } from "./stories";
import { WebhooksApi, type Delivery, type Endpoint } from "./webhooksApi";

/** Owners and admins manage an organization's webhooks. */
export const canManageWebhooks = (role: string) => role === "owner" || role === "admin";

const STATUS_LABELS: Record<string, string> = { pending: "Sending", delivered: "Delivered", failed: "Failed" };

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
  if (!org) return <p>Organization not found.</p>;
  if (!canManageWebhooks(org.role)) return <p>Only owners and admins of {org.name} manage webhooks.</p>;
  const reload = () => {
    endpoints.reload();
    setVersion((v) => v + 1);
  };
  return (
    <section>
      <h1>Webhooks</h1>
      <p>
        {org.name}'s own systems get signed JSON when the events they pick happen. Each request carries a{" "}
        <code>Webhook-Signature</code> header to check with the endpoint's secret. An endpoint whose deliveries
        keep failing is turned off; send it a test, then turn it back on.{" "}
        <Link to={`/orgs/${orgId}`}>Back to {org.name}</Link>
      </p>
      {secret && (
        <p role="status">
          Copy the signing secret for {secret.url} now; it is not shown again: <code>{secret.secret}</code>{" "}
          <button onClick={() => setSecret(null)}>Done</button>
        </p>
      )}
      <h2>Endpoints</h2>
      {endpoints.error && <p role="alert">{endpoints.error}</p>}
      {endpoints.data && endpoints.data.length === 0 && <p>No endpoints yet.</p>}
      {endpoints.data && endpoints.data.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>URL</th>
              <th>Events</th>
              <th>Secret</th>
              <th>State</th>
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
      <h2>Latest deliveries</h2>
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

  const load = useCallback(
    async (before?: string) => {
      setError(null);
      try {
        const page = await api.deliveries({ endpointId, status, before }, PAGE);
        setRows((old) => (before ? [...(old ?? []), ...page] : page));
        setMore(page.length === PAGE);
      } catch (e) {
        setError(message(e));
      }
    },
    [api, endpointId, status],
  );
  useEffect(() => {
    void load();
  }, [load, version, tick]);
  const refresh = () => setTick((t) => t + 1);

  return (
    <>
      <label>
        Endpoint{" "}
        <select value={endpointId} onChange={(e) => setEndpointId(e.target.value)}>
          <option value="">All</option>
          {endpoints.map((ep) => (
            <option key={ep.id} value={ep.id}>
              {ep.url}
            </option>
          ))}
        </select>
      </label>{" "}
      <label>
        Status{" "}
        <select value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="">All</option>
          {Object.entries(STATUS_LABELS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </label>{" "}
      <button onClick={refresh}>Refresh</button>
      {error && <p role="alert">{error}</p>}
      {rows && rows.length === 0 && <p>{endpointId || status ? "No deliveries match." : "Nothing sent yet."}</p>}
      {rows && rows.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>Event</th>
              <th>Sent to</th>
              <th>Status</th>
              <th>Attempts</th>
              <th>Last error</th>
              <th>Created</th>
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
      {more && rows && <button onClick={() => void load(rows[rows.length - 1].id)}>Show older</button>}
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
      <td>{ep.events.includes("*") ? "All events" : ep.events.join(", ")}</td>
      <td>…{ep.secret_hint}</td>
      <td>
        {ep.disabled_at ? (
          <>
            Turned off {when(ep.disabled_at)}
            {ep.disabled_reason && <div>{ep.disabled_reason}</div>}
          </>
        ) : (
          "On"
        )}
      </td>
      <td>
        <button onClick={run(async () => { await api.test(ep.id); setNote("Test event queued."); onChanged(); })}>
          Send test
        </button>{" "}
        <button onClick={run(async () => onSecret({ url: ep.url, secret: await api.rotate(ep.id) }))}>Rotate secret</button>{" "}
        <button onClick={run(async () => { await api.setEnabled(ep.id, !!ep.disabled_at); onChanged(); })}>
          {ep.disabled_at ? "Turn on" : "Turn off"}
        </button>{" "}
        {asking ? (
          <>
            Remove this endpoint? <button onClick={run(async () => { await api.remove(ep.id); onChanged(); })}>Remove</button>{" "}
            <button onClick={() => setAsking(false)}>Keep</button>
          </>
        ) : (
          <button onClick={() => setAsking(true)}>Remove…</button>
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
  const events = (offered.data ?? []).filter((e) => e !== "webhook.test");
  const toggle = (e: string) => setPicked((p) => (p.includes(e) ? p.filter((x) => x !== e) : [...p, e]));
  const submit = async (ev: FormEvent) => {
    ev.preventDefault();
    setErr(null);
    if (!all && picked.length === 0) {
      setErr("Pick at least one event, or all events.");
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
    <form onSubmit={submit} aria-label="New endpoint">
      <h3>Add an endpoint</h3>
      <label>
        URL <input type="url" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://" required />
      </label>
      <label>
        Description <input value={description} onChange={(e) => setDescription(e.target.value)} maxLength={200} />
      </label>
      <fieldset>
        <legend>Events</legend>
        <label>
          <input type="checkbox" checked={all} onChange={() => setAll(!all)} /> All events
        </label>
        {!all &&
          events.map((e) => (
            <label key={e}>
              <input type="checkbox" checked={picked.includes(e)} onChange={() => toggle(e)} /> {e}
            </label>
          ))}
      </fieldset>
      <button>Add endpoint</button>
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
  const target = endpoints.find((e) => e.id === d.endpoint_id)?.url ?? "Removed endpoint";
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
      <td>{STATUS_LABELS[d.status] ?? d.status}</td>
      <td>{d.attempts}</td>
      <td>{d.last_error ?? ""}</td>
      <td>{when(d.created_at)}</td>
      <td>
        {d.status === "failed" && <button onClick={resend}>Resend</button>}
        {err && <span role="alert"> {err}</span>}
      </td>
    </tr>
  );
}
