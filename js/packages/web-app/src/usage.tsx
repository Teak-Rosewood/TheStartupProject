import { useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { unwrap, type ApiClient, type Schemas } from "@tsp/api-client";
import { useSession } from "./session";
import { useAsync } from "./stories";

export type UsageSummary = Schemas["UsageSummary"];

/** Owners and admins see what the organization's AI calls cost and how fast they were. */
export const canSeeUsage = (role: string) => role === "owner" || role === "admin";

export const PERIODS = [7, 30, 90] as const;

const KIND_LABELS: Record<string, string> = {
  "ai.chat": "Chat",
  "ai.embed": "Embeddings",
  "ai.retrieve": "Retrieval",
};

export function usage(client: ApiClient, orgId: string, days: number): Promise<UsageSummary> {
  return unwrap(client.GET("/api/orgs/{org_id}/usage", { params: { path: { org_id: orgId }, query: { days } } }));
}

const n = (v: number) => v.toLocaleString("en-IN");
const ms = (v: number | null | undefined) => (v == null ? "–" : v >= 1000 ? `${(v / 1000).toFixed(1)} s` : `${v} ms`);
/** Failed calls as a share of all calls that reached a model. */
export const errorRate = (requests: number, errors: number) =>
  requests + errors === 0 ? "–" : `${((100 * errors) / (requests + errors)).toFixed(1)}%`;

/** An organization's AI usage: credits, tokens, failures and latency by model, kind and day. */
export function Usage() {
  const { orgId = "" } = useParams();
  const { client, me } = useSession();
  const org = me.organizations.find((o) => o.id === orgId);
  const [days, setDays] = useState<number>(30);
  const allowed = !!org && canSeeUsage(org.role);
  const load = useMemo(() => () => (allowed ? usage(client, orgId, days) : Promise.resolve(undefined)), [allowed, client, orgId, days]);
  const summary = useAsync(load, [load]);
  if (!org) return <p>Organization not found.</p>;
  if (!allowed) return <p>Only owners and admins of {org.name} see its usage.</p>;
  const u = summary.data;
  return (
    <section>
      <h1>Usage</h1>
      <p>
        What {org.name}'s AI calls cost in credits and how long they took. Failed calls cost nothing and are counted
        apart. <Link to={`/orgs/${orgId}`}>Back to {org.name}</Link>
      </p>
      <label>
        Period{" "}
        <select value={days} onChange={(e) => setDays(Number(e.target.value))}>
          {PERIODS.map((d) => (
            <option key={d} value={d}>
              Last {d} days
            </option>
          ))}
        </select>
      </label>
      {summary.error && <p role="alert">{summary.error}</p>}
      {u && (
        <>
          <dl className="totals">
            <dt>Calls</dt>
            <dd>{n(u.requests)}</dd>
            <dt>Credits</dt>
            <dd>{n(u.credits)}</dd>
            <dt>Tokens in / out</dt>
            <dd>
              {n(u.tokens_in)} / {n(u.tokens_out)}
            </dd>
            <dt>Failed</dt>
            <dd>
              {n(u.errors ?? 0)} ({errorRate(u.requests, u.errors ?? 0)})
            </dd>
            {(u.blocked ?? 0) > 0 && (
              <>
                <dt>Blocked by content rules</dt>
                <dd>{n(u.blocked ?? 0)}</dd>
              </>
            )}
          </dl>
          {u.requests === 0 && (u.errors ?? 0) === 0 ? (
            <p>No AI calls in the last {u.days} days.</p>
          ) : (
            <>
              <h2>By model</h2>
              <table>
                <thead>
                  <tr>
                    <th>Model</th>
                    <th>Calls</th>
                    <th>Credits</th>
                    <th>Tokens in</th>
                    <th>Tokens out</th>
                    <th>Failed</th>
                    <th>p50</th>
                    <th>p95</th>
                  </tr>
                </thead>
                <tbody>
                  {u.by_model.map((m) => (
                    <tr key={m.model}>
                      <td>{m.model}</td>
                      <td>{n(m.requests)}</td>
                      <td>{n(m.credits)}</td>
                      <td>{n(m.tokens_in ?? 0)}</td>
                      <td>{n(m.tokens_out ?? 0)}</td>
                      <td>{errorRate(m.requests, m.errors ?? 0)}</td>
                      <td>{ms(m.p50_ms)}</td>
                      <td>{ms(m.p95_ms)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <h2>By kind</h2>
              <table>
                <thead>
                  <tr>
                    <th>Kind</th>
                    <th>Calls</th>
                    <th>Credits</th>
                  </tr>
                </thead>
                <tbody>
                  {(u.by_kind ?? []).map((k) => (
                    <tr key={k.kind}>
                      <td>{KIND_LABELS[k.kind] ?? k.kind}</td>
                      <td>{n(k.requests)}</td>
                      <td>{n(k.credits)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <h2>By day</h2>
              <table>
                <thead>
                  <tr>
                    <th>Day</th>
                    <th>Calls</th>
                    <th>Credits</th>
                    <th>Failed</th>
                  </tr>
                </thead>
                <tbody>
                  {u.by_day.map((d) => (
                    <tr key={d.day}>
                      <td>{d.day}</td>
                      <td>{n(d.requests)}</td>
                      <td>{n(d.credits)}</td>
                      <td>{n(d.errors ?? 0)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
        </>
      )}
    </section>
  );
}
