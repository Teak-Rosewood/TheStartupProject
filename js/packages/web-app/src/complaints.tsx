import { useMemo, useState, type FormEvent } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { useSession } from "./session";
import { ComplaintsApi, type Complaint, type ComplaintFilter } from "./complaintsApi";
import { useI18n } from "./i18n";
import type { I18n } from "./i18n/translate";
import { CORRECTION_KINDS, useAsync, useCms, when, message } from "./stories";

const FILTERS: ComplaintFilter[] = ["open", "escalated", "resolved", "rejected"];
function useComplaints() {
  const { orgId } = useCms();
  const { client } = useSession();
  return useMemo(() => new ComplaintsApi(client, orgId), [client, orgId]);
}

/** The next deadline a complaint is held to: acknowledging it, then resolving it. */
function due(c: Complaint, i18n: I18n): string {
  const { t } = i18n;
  if (c.closed_at) return t("complaints.closed", { when: when(c.closed_at, i18n) });
  if (!c.acknowledged_at && c.ack_due_at) return t("complaints.ackBy", { when: when(c.ack_due_at, i18n) });
  if (c.resolve_due_at) return t("complaints.resolveBy", { when: when(c.resolve_due_at, i18n) });
  return "";
}

const overdue = (c: Complaint) => {
  if (c.closed_at) return false;
  const at = !c.acknowledged_at ? c.ack_due_at : c.resolve_due_at;
  return !!at && new Date(at).getTime() < Date.now();
};

/** The complaints desk: open complaints by default, with the deadline each one is held to. */
export function ComplaintsDesk() {
  const { orgId } = useCms();
  const api = useComplaints();
  const i18n = useI18n();
  const { t, label } = i18n;
  const [params, setParams] = useSearchParams();
  const status = (params.get("status") as ComplaintFilter | null) ?? "open";
  const { data, error } = useAsync(() => api.list(status), [api, status]);
  return (
    <section>
      <h1>{t("complaints.title")}</h1>
      <p>
        <Link to={`/orgs/${orgId}/complaints/report`}>{t("complaints.report")}</Link> ·{" "}
        <Link to={`/orgs/${orgId}/stories`}>{t("complaints.stories")}</Link>
      </p>
      <p className="filters" role="group" aria-label={t("complaints.filter")}>
        {FILTERS.map((s) => (
          <button key={s} aria-pressed={status === s} onClick={() => setParams({ status: s })}>
            {label("complaintStatus", s)}
          </button>
        ))}
      </p>
      {error && <p role="alert">{error}</p>}
      {data && data.length === 0 && <p>{t("complaints.none")}</p>}
      {data && data.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>{t("complaints.reference")}</th>
              <th>{t("complaints.category")}</th>
              <th>{t("complaints.status")}</th>
              <th>{t("complaints.level")}</th>
              <th>{t("complaints.assignedTo")}</th>
              <th>{t("complaints.deadline")}</th>
            </tr>
          </thead>
          <tbody>
            {data.map((c) => (
              <tr key={c.id}>
                <td>
                  <Link to={`/orgs/${orgId}/complaints/${c.id}`}>{c.reference}</Link>
                </td>
                <td>{label("complaintCategory", c.category)}</td>
                <td>{label("complaintStatus", c.status)}</td>
                <td>{c.level}</td>
                <td>{c.assigned_to ?? ""}</td>
                <td className={overdue(c) ? "overdue" : undefined}>
                  {due(c, i18n)}
                  {overdue(c) && ` ${t("complaints.overdue")}`}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

/** One complaint: what the complainant wrote, its history, and what staff can do next. */
export function ComplaintPage() {
  const { complaintId = "" } = useParams();
  const { orgId, reviewer } = useCms();
  const { me } = useSession();
  const api = useComplaints();
  const i18n = useI18n();
  const { t, label } = i18n;
  const { data: c, error, reload } = useAsync(() => api.get(complaintId), [api, complaintId]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [assignee, setAssignee] = useState("");
  const [resolution, setResolution] = useState("");
  const [withCorrection, setWithCorrection] = useState(false);
  const [kind, setKind] = useState<string>(CORRECTION_KINDS[0]);
  const [correction, setCorrection] = useState("");

  // `sentNote`: the action sent what was in the note box, so it can be emptied.
  const run = async (fn: () => Promise<unknown>, after: string, sentNote = false) => {
    setBusy(true);
    setErr(null);
    setDone(null);
    try {
      await fn();
      if (sentNote) setText("");
      setDone(after);
      reload();
    } catch (e) {
      setErr(message(e));
    } finally {
      setBusy(false);
    }
  };
  const needText = (missing: string, fn: () => Promise<unknown>, after: string) => () => {
    if (!text.trim()) return setErr(missing);
    void run(fn, after, true);
  };
  const assign = (e: FormEvent) => {
    e.preventDefault();
    const who = assignee.trim();
    if (!who) return setErr(t("complaints.sayWho"));
    void run(() => api.assign(complaintId, who), t("complaints.assigned", { who }));
  };
  const resolve = (e: FormEvent) => {
    e.preventDefault();
    if (!resolution.trim()) return setErr(t("complaints.needOutcome"));
    if (withCorrection && !correction.trim()) return setErr(t("complaints.needCorrection"));
    void run(
      () => api.resolve(complaintId, resolution, withCorrection ? { kind, note: correction } : undefined),
      t("complaints.resolved"),
    );
  };

  if (error) return <p role="alert">{error}</p>;
  if (!c) return <p>{t("common.loading")}</p>;
  const closed = !!c.closed_at;
  return (
    <section>
      <p>
        <Link to={`/orgs/${orgId}/complaints`}>{t("complaints.back")}</Link>
      </p>
      <h1>{t("complaints.heading", { reference: c.reference })}</h1>
      <dl>
        <dt>{t("complaints.status")}</dt>
        <dd>
          {label("complaintStatus", c.status)}
          {c.level > 1 && ` ${t("complaints.atLevel", { level: c.level })}`}
        </dd>
        <dt>{t("complaints.category")}</dt>
        <dd>{label("complaintCategory", c.category)}</dd>
        <dt>{t("complaints.from")}</dt>
        <dd>
          {c.complainant_name} ({c.email})
        </dd>
        <dt>{t("complaints.received")}</dt>
        <dd>{when(c.received_at, i18n)}</dd>
        {due(c, i18n) && (
          <>
            <dt>{t("complaints.deadline")}</dt>
            <dd>
              {due(c, i18n)}
              {overdue(c) && ` ${t("complaints.overdue")}`}
            </dd>
          </>
        )}
        {c.assigned_to && (
          <>
            <dt>{t("complaints.assignedTo")}</dt>
            <dd>{c.assigned_to}</dd>
          </>
        )}
        {c.item_id && (
          <>
            <dt>{t("complaints.story")}</dt>
            <dd>
              <Link to={`/orgs/${orgId}/stories/${c.item_id}/review`}>{t("complaints.openStory")}</Link>
            </dd>
          </>
        )}
      </dl>
      <h2>{t("complaints.message")}</h2>
      <blockquote className="complaint-message">{c.message}</blockquote>
      {c.resolution && (
        <>
          <h2>{t("complaints.outcome")}</h2>
          <p>{c.resolution}</p>
        </>
      )}
      <h2>{t("complaints.history")}</h2>
      <ol className="history">
        {c.events.map((ev, i) => (
          <li key={i}>
            {t("complaints.event", { when: when(ev.at, i18n), what: label("complaintEvent", ev.kind), actor: ev.actor })}
            {ev.note ? `: ${ev.note}` : ""}
          </li>
        ))}
      </ol>
      {err && <p role="alert">{err}</p>}
      {done && <p role="status">{done}</p>}
      {!closed && (
        <>
          <h2>{t("complaints.next")}</h2>
          <p>
            {!c.acknowledged_at && (
              <button disabled={busy} onClick={() => void run(() => api.acknowledge(complaintId, text), t("complaints.acknowledged"), true)}>
                {t("complaints.acknowledge")}
              </button>
            )}{" "}
            {c.status !== "in_progress" && c.acknowledged_at && (
              <button disabled={busy} onClick={() => void run(() => api.start(complaintId), t("complaints.started"))}>
                {t("complaints.start")}
              </button>
            )}
          </p>
          <form onSubmit={assign}>
            <label>
              {t("complaints.assignTo")} <input value={assignee} onChange={(e) => setAssignee(e.target.value)} placeholder={me.email ?? ""} />
            </label>{" "}
            <button disabled={busy}>{t("complaints.assign")}</button>
          </form>
          <p>
            <label>
              {t("complaints.noteOrReason")}
              <textarea value={text} onChange={(e) => setText(e.target.value)} />
            </label>
          </p>
          <p>
            <button disabled={busy} onClick={needText(t("complaints.needNote"), () => api.note(complaintId, text), t("complaints.noteAdded"))}>
              {t("complaints.addNote")}
            </button>{" "}
            {reviewer && (
              <>
                <button
                  disabled={busy || c.level >= 3}
                  onClick={needText(t("complaints.needEscalate"), () => api.escalate(complaintId, text), t("complaints.escalated"))}
                >
                  {t("complaints.escalate")}
                </button>{" "}
                <button
                  disabled={busy}
                  onClick={needText(t("complaints.needReject"), () => api.reject(complaintId, text), t("complaints.rejected"))}
                >
                  {t("complaints.reject")}
                </button>
              </>
            )}
          </p>
          {reviewer ? (
            <form onSubmit={resolve}>
              <h3>{t("complaints.resolveTitle")}</h3>
              <label>
                {t("complaints.outcomeFor")}
                <textarea value={resolution} onChange={(e) => setResolution(e.target.value)} />
              </label>
              {c.item_id && (
                <p>
                  <label>
                    <input type="checkbox" checked={withCorrection} onChange={(e) => setWithCorrection(e.target.checked)} />{" "}
                    {t("complaints.addStoryNote")}
                  </label>
                </p>
              )}
              {withCorrection && (
                <p>
                  <label>
                    {t("complaints.kind")}{" "}
                    <select value={kind} onChange={(e) => setKind(e.target.value)}>
                      {CORRECTION_KINDS.map((k) => (
                        <option key={k} value={k}>
                          {label("correction", k)}
                        </option>
                      ))}
                    </select>
                  </label>{" "}
                  <label>
                    {t("complaints.noteForReaders")}
                    <textarea value={correction} onChange={(e) => setCorrection(e.target.value)} />
                  </label>
                </p>
              )}
              <button disabled={busy}>{t("complaints.resolve")}</button>
            </form>
          ) : (
            <p>{t("complaints.ownersOnly")}</p>
          )}
        </>
      )}
    </section>
  );
}

/** The current month where the reader is, not in UTC. */
const thisMonth = () => {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;
};

/** Complaints received in one month, by category and status, with the CSV the regulator asks for. */
export function ComplaintsReport() {
  const { orgId } = useCms();
  const api = useComplaints();
  const { t, label } = useI18n();
  const [month, setMonth] = useState(thisMonth());
  const { data, error } = useAsync(() => api.report(month), [api, month]);
  const [err, setErr] = useState<string | null>(null);
  const download = async () => {
    setErr(null);
    try {
      const csv = await api.reportCsv(month);
      const url = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
      const a = document.createElement("a");
      a.href = url;
      a.download = `complaints-${month}.csv`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      setErr(message(e));
    }
  };
  const measured = (n: number | null | undefined, unit: "complaints.hours" | "complaints.days") =>
    n == null ? t("complaints.noData") : t(unit, { value: n.toFixed(1) });
  return (
    <section>
      <p>
        <Link to={`/orgs/${orgId}/complaints`}>{t("complaints.back")}</Link>
      </p>
      <h1>{t("complaints.reportTitle")}</h1>
      <p>
        <label>
          {t("complaints.month")} <input type="month" value={month} onChange={(e) => e.target.value && setMonth(e.target.value)} />
        </label>{" "}
        <button onClick={() => void download()}>{t("complaints.csv")}</button>
      </p>
      {(error || err) && <p role="alert">{error ?? err}</p>}
      {data && (
        <>
          <dl>
            <dt>{t("complaints.total")}</dt>
            <dd>{data.total}</dd>
            <dt>{t("complaints.totalEscalated")}</dt>
            <dd>{data.escalated}</dd>
            <dt>{t("complaints.medianAck")}</dt>
            <dd>{measured(data.median_hours_to_acknowledge, "complaints.hours")}</dd>
            <dt>{t("complaints.medianResolve")}</dt>
            <dd>{measured(data.median_days_to_resolve, "complaints.days")}</dd>
          </dl>
          <h2>{t("complaints.byCategory")}</h2>
          <ul>
            {Object.entries(data.by_category).map(([k, n]) => (
              <li key={k}>
                {label("complaintCategory", k)}: {n}
              </li>
            ))}
          </ul>
          <h2>{t("complaints.byStatus")}</h2>
          <ul>
            {Object.entries(data.by_status).map(([k, n]) => (
              <li key={k}>
                {label("complaintStatus", k)}: {n}
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
