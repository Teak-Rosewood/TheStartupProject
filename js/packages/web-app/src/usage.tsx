import { useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { unwrap, type ApiClient, type Schemas } from "@tsp/api-client";
import { useSession } from "./session";
import { useAsync } from "./stories";
import { useI18n } from "./i18n";

export type UsageSummary = Schemas["UsageSummary"];

/** Owners and admins see what the organization's AI calls cost and how fast they were. */
export const canSeeUsage = (role: string) => role === "owner" || role === "admin";

export const PERIODS = [7, 30, 90] as const;

export function usage(client: ApiClient, orgId: string, days: number): Promise<UsageSummary> {
  return unwrap(client.GET("/api/orgs/{org_id}/usage", { params: { path: { org_id: orgId }, query: { days } } }));
}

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
  const { t, label, lang, locale } = useI18n();
  if (!org) return <p>{t("common.orgNotFound")}</p>;
  if (!allowed) return <p>{t("usage.ownersOnly", { org: org.name })}</p>;
  // English keeps the Indian grouping (1,00,000) the kit bills in.
  const n = (v: number) => v.toLocaleString(lang === "en" ? "en-IN" : locale);
  const ms = (v: number | null | undefined) =>
    v == null ? "–" : v >= 1000 ? t("usage.seconds", { value: (v / 1000).toFixed(1) }) : t("usage.milliseconds", { value: v });
  const u = summary.data;
  return (
    <section>
      <h1>{t("usage.title")}</h1>
      <p>
        {t("usage.intro", { org: org.name })} <Link to={`/orgs/${orgId}`}>{t("common.backTo", { name: org.name })}</Link>
      </p>
      <label>
        {t("usage.period")}{" "}
        <select value={days} onChange={(e) => setDays(Number(e.target.value))}>
          {PERIODS.map((d) => (
            <option key={d} value={d}>
              {t("usage.lastDays", { days: d })}
            </option>
          ))}
        </select>
      </label>
      {summary.error && <p role="alert">{summary.error}</p>}
      {u && (
        <>
          <dl className="totals">
            <dt>{t("usage.calls")}</dt>
            <dd>{n(u.requests)}</dd>
            <dt>{t("usage.credits")}</dt>
            <dd>{n(u.credits)}</dd>
            <dt>{t("usage.tokens")}</dt>
            <dd>
              {n(u.tokens_in)} / {n(u.tokens_out)}
            </dd>
            <dt>{t("usage.failed")}</dt>
            <dd>
              {n(u.errors ?? 0)} ({errorRate(u.requests, u.errors ?? 0)})
            </dd>
            {(u.blocked ?? 0) > 0 && (
              <>
                <dt>{t("usage.blocked")}</dt>
                <dd>{n(u.blocked ?? 0)}</dd>
              </>
            )}
          </dl>
          {u.requests === 0 && (u.errors ?? 0) === 0 ? (
            <p>{t("usage.none", { days: u.days })}</p>
          ) : (
            <>
              <h2>{t("usage.byModel")}</h2>
              <table>
                <thead>
                  <tr>
                    <th>{t("usage.model")}</th>
                    <th>{t("usage.calls")}</th>
                    <th>{t("usage.credits")}</th>
                    <th>{t("usage.tokensIn")}</th>
                    <th>{t("usage.tokensOut")}</th>
                    <th>{t("usage.failed")}</th>
                    <th>{t("usage.p50")}</th>
                    <th>{t("usage.p95")}</th>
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
              <h2>{t("usage.byKind")}</h2>
              <table>
                <thead>
                  <tr>
                    <th>{t("usage.kind")}</th>
                    <th>{t("usage.calls")}</th>
                    <th>{t("usage.credits")}</th>
                  </tr>
                </thead>
                <tbody>
                  {(u.by_kind ?? []).map((k) => (
                    <tr key={k.kind}>
                      <td>{label("usageKind", k.kind)}</td>
                      <td>{n(k.requests)}</td>
                      <td>{n(k.credits)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <h2>{t("usage.byDay")}</h2>
              <table>
                <thead>
                  <tr>
                    <th>{t("usage.day")}</th>
                    <th>{t("usage.calls")}</th>
                    <th>{t("usage.credits")}</th>
                    <th>{t("usage.failed")}</th>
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
