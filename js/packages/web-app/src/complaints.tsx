import { useMemo, useState, type FormEvent } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { useSession } from "./session";
import { COMPLAINT_STATUS_LABELS, ComplaintsApi, type Complaint, type ComplaintFilter } from "./complaintsApi";
import { CORRECTION_KINDS, useAsync, useCms, when, message } from "./stories";

const FILTERS: ComplaintFilter[] = ["open", "escalated", "resolved", "rejected"];
const CATEGORY_LABELS: Record<string, string> = {
  accuracy: "Accuracy",
  privacy: "Privacy",
  copyright: "Copyright",
  harmful: "Harmful content",
  other: "Other",
};
const EVENT_LABELS: Record<string, string> = {
  received: "Received",
  acknowledged: "Acknowledged",
  assigned: "Assigned",
  in_progress: "Work started",
  note: "Note",
  escalated: "Escalated",
  resolved: "Resolved",
  rejected: "Rejected",
};

const label = (labels: Record<string, string>, key: string) => labels[key] ?? key;
const statusLabel = (s: string) => label(COMPLAINT_STATUS_LABELS, s);

function useComplaints() {
  const { orgId } = useCms();
  const { client } = useSession();
  return useMemo(() => new ComplaintsApi(client, orgId), [client, orgId]);
}

/** The next deadline a complaint is held to: acknowledging it, then resolving it. */
function due(c: Complaint): string {
  if (c.closed_at) return `Closed ${when(c.closed_at)}`;
  if (!c.acknowledged_at && c.ack_due_at) return `Acknowledge by ${when(c.ack_due_at)}`;
  if (c.resolve_due_at) return `Resolve by ${when(c.resolve_due_at)}`;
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
  const [params, setParams] = useSearchParams();
  const status = (params.get("status") as ComplaintFilter | null) ?? "open";
  const { data, error } = useAsync(() => api.list(status), [api, status]);
  return (
    <section>
      <h1>Complaints</h1>
      <p>
        <Link to={`/orgs/${orgId}/complaints/report`}>Monthly report</Link> · <Link to={`/orgs/${orgId}/stories`}>Stories</Link>
      </p>
      <p className="filters" role="group" aria-label="Filter by status">
        {FILTERS.map((s) => (
          <button key={s} aria-pressed={status === s} onClick={() => setParams({ status: s })}>
            {statusLabel(s)}
          </button>
        ))}
      </p>
      {error && <p role="alert">{error}</p>}
      {data && data.length === 0 && <p>No complaints here.</p>}
      {data && data.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>Reference</th>
              <th>Category</th>
              <th>Status</th>
              <th>Level</th>
              <th>Assigned to</th>
              <th>Deadline</th>
            </tr>
          </thead>
          <tbody>
            {data.map((c) => (
              <tr key={c.id}>
                <td>
                  <Link to={`/orgs/${orgId}/complaints/${c.id}`}>{c.reference}</Link>
                </td>
                <td>{label(CATEGORY_LABELS, c.category)}</td>
                <td>{statusLabel(c.status)}</td>
                <td>{c.level}</td>
                <td>{c.assigned_to ?? ""}</td>
                <td className={overdue(c) ? "overdue" : undefined}>
                  {due(c)}
                  {overdue(c) && " (overdue)"}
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

  const run = async (fn: () => Promise<unknown>, after: string) => {
    setBusy(true);
    setErr(null);
    setDone(null);
    try {
      await fn();
      setText("");
      setDone(after);
      reload();
    } catch (e) {
      setErr(message(e));
    } finally {
      setBusy(false);
    }
  };
  const needText = (what: string, fn: () => Promise<unknown>, after: string) => () => {
    if (!text.trim()) return setErr(`Write ${what} first.`);
    void run(fn, after);
  };
  const assign = (e: FormEvent) => {
    e.preventDefault();
    const who = assignee.trim();
    if (!who) return setErr("Say who takes the complaint.");
    void run(() => api.assign(complaintId, who), `Assigned to ${who}.`);
  };
  const resolve = (e: FormEvent) => {
    e.preventDefault();
    if (!resolution.trim()) return setErr("Write the outcome the complainant will read.");
    if (withCorrection && !correction.trim()) return setErr("Write the note readers see with the story.");
    void run(
      () => api.resolve(complaintId, resolution, withCorrection ? { kind, note: correction } : undefined),
      "Complaint resolved.",
    );
  };

  if (error) return <p role="alert">{error}</p>;
  if (!c) return <p>Loading…</p>;
  const closed = !!c.closed_at;
  return (
    <section>
      <p>
        <Link to={`/orgs/${orgId}/complaints`}>Back to complaints</Link>
      </p>
      <h1>Complaint {c.reference}</h1>
      <dl>
        <dt>Status</dt>
        <dd>
          {statusLabel(c.status)}
          {c.level > 1 && ` (level ${c.level})`}
        </dd>
        <dt>Category</dt>
        <dd>{label(CATEGORY_LABELS, c.category)}</dd>
        <dt>From</dt>
        <dd>
          {c.complainant_name} ({c.email})
        </dd>
        <dt>Received</dt>
        <dd>{when(c.received_at)}</dd>
        {due(c) && (
          <>
            <dt>Deadline</dt>
            <dd>
              {due(c)}
              {overdue(c) && " (overdue)"}
            </dd>
          </>
        )}
        {c.assigned_to && (
          <>
            <dt>Assigned to</dt>
            <dd>{c.assigned_to}</dd>
          </>
        )}
        {c.item_id && (
          <>
            <dt>Story</dt>
            <dd>
              <Link to={`/orgs/${orgId}/stories/${c.item_id}/review`}>Open the story</Link>
            </dd>
          </>
        )}
      </dl>
      <h2>Message</h2>
      <blockquote className="complaint-message">{c.message}</blockquote>
      {c.resolution && (
        <>
          <h2>Outcome</h2>
          <p>{c.resolution}</p>
        </>
      )}
      <h2>History</h2>
      <ol className="history">
        {c.events.map((ev, i) => (
          <li key={i}>
            {when(ev.at)}: {label(EVENT_LABELS, ev.kind)} by {ev.actor}
            {ev.note ? `: ${ev.note}` : ""}
          </li>
        ))}
      </ol>
      {err && <p role="alert">{err}</p>}
      {done && <p role="status">{done}</p>}
      {!closed && (
        <>
          <h2>Next steps</h2>
          <p>
            {!c.acknowledged_at && (
              <button disabled={busy} onClick={() => void run(() => api.acknowledge(complaintId, text), "Acknowledged.")}>
                Acknowledge
              </button>
            )}{" "}
            {c.status !== "in_progress" && c.acknowledged_at && (
              <button disabled={busy} onClick={() => void run(() => api.start(complaintId), "Work started.")}>
                Start work
              </button>
            )}
          </p>
          <form onSubmit={assign}>
            <label>
              Assign to <input value={assignee} onChange={(e) => setAssignee(e.target.value)} placeholder={me.email ?? ""} />
            </label>{" "}
            <button disabled={busy}>Assign</button>
          </form>
          <p>
            <label>
              Note or reason
              <textarea value={text} onChange={(e) => setText(e.target.value)} />
            </label>
          </p>
          <p>
            <button disabled={busy} onClick={needText("a note", () => api.note(complaintId, text), "Note added.")}>
              Add note
            </button>{" "}
            {reviewer && (
              <>
                <button
                  disabled={busy || c.level >= 3}
                  onClick={needText("why it goes up a level", () => api.escalate(complaintId, text), "Complaint escalated.")}
                >
                  Escalate
                </button>{" "}
                <button
                  disabled={busy}
                  onClick={needText("why it is rejected", () => api.reject(complaintId, text), "Complaint rejected.")}
                >
                  Reject
                </button>
              </>
            )}
          </p>
          {reviewer ? (
            <form onSubmit={resolve}>
              <h3>Resolve</h3>
              <label>
                Outcome for the complainant
                <textarea value={resolution} onChange={(e) => setResolution(e.target.value)} />
              </label>
              {c.item_id && (
                <p>
                  <label>
                    <input type="checkbox" checked={withCorrection} onChange={(e) => setWithCorrection(e.target.checked)} />{" "}
                    Add a note for readers to the story
                  </label>
                </p>
              )}
              {withCorrection && (
                <p>
                  <label>
                    Kind{" "}
                    <select value={kind} onChange={(e) => setKind(e.target.value)}>
                      {CORRECTION_KINDS.map((k) => (
                        <option key={k}>{k}</option>
                      ))}
                    </select>
                  </label>{" "}
                  <label>
                    Note for readers
                    <textarea value={correction} onChange={(e) => setCorrection(e.target.value)} />
                  </label>
                </p>
              )}
              <button disabled={busy}>Resolve</button>
            </form>
          ) : (
            <p>Only owners and admins of this organization can resolve, reject or escalate complaints.</p>
          )}
        </>
      )}
    </section>
  );
}

const thisMonth = () => new Date().toISOString().slice(0, 7);

/** Complaints received in one month, by category and status, with the CSV the regulator asks for. */
export function ComplaintsReport() {
  const { orgId } = useCms();
  const api = useComplaints();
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
  const hours = (n: number | null | undefined, unit: string) => (n == null ? "No data" : `${n.toFixed(1)} ${unit}`);
  return (
    <section>
      <p>
        <Link to={`/orgs/${orgId}/complaints`}>Back to complaints</Link>
      </p>
      <h1>Complaints report</h1>
      <p>
        <label>
          Month <input type="month" value={month} onChange={(e) => e.target.value && setMonth(e.target.value)} />
        </label>{" "}
        <button onClick={() => void download()}>Download CSV</button>
      </p>
      {(error || err) && <p role="alert">{error ?? err}</p>}
      {data && (
        <>
          <dl>
            <dt>Received</dt>
            <dd>{data.total}</dd>
            <dt>Escalated</dt>
            <dd>{data.escalated}</dd>
            <dt>Median time to acknowledge</dt>
            <dd>{hours(data.median_hours_to_acknowledge, "hours")}</dd>
            <dt>Median time to resolve</dt>
            <dd>{hours(data.median_days_to_resolve, "days")}</dd>
          </dl>
          <h2>By category</h2>
          <ul>
            {Object.entries(data.by_category).map(([k, n]) => (
              <li key={k}>
                {label(CATEGORY_LABELS, k)}: {n}
              </li>
            ))}
          </ul>
          <h2>By status</h2>
          <ul>
            {Object.entries(data.by_status).map(([k, n]) => (
              <li key={k}>
                {statusLabel(k)}: {n}
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
