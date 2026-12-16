import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ApiError, unwrap, type ApiClient, type Schemas } from "@tsp/api-client";
import { useSession } from "./session";

export type QueuedTake = Schemas["QueuedSubmission"];
export type Appeal = Schemas["AppealedSubmission"];

/** Owners and admins are reviewers in the editor's roles, so they decide held takes and appeals. */
export const canReviewTakes = (role: string) => role === "owner" || role === "admin";

/** Moderation scores as "civility 0.62, relevance 0.40", lowest first, so the reason it was held reads first. */
export function scoreLine(scores: Record<string, unknown>): string {
  return Object.entries(scores)
    .filter((e): e is [string, number] => typeof e[1] === "number")
    .sort((a, b) => a[1] - b[1])
    .map(([k, v]) => `${k} ${v.toFixed(2)}`)
    .join(", ");
}

/** The reader's own words from an appeal complaint, which the API writes after "Reader says:". */
export function readerMessage(appeal: string): string {
  const i = appeal.indexOf("Reader says:");
  return i < 0 ? appeal : appeal.slice(i + "Reader says:".length).trim();
}

export function takesApi(client: ApiClient, orgId: string) {
  const header = { "x-org-id": orgId };
  const sub = (id: string) => ({ header, path: { submission_id: id } });
  return {
    queue: () => unwrap(client.GET("/api/engage/staff/review-queue", { params: { header } })),
    appeals: () => unwrap(client.GET("/api/engage/staff/appeals", { params: { header } })),
    review: (id: string, accept: boolean, note = "") =>
      unwrap(client.POST("/api/engage/staff/submissions/{submission_id}/review", { params: sub(id), body: { accept, note } })),
    decide: (id: string, upheld: boolean, resolution: string) =>
      unwrap(
        client.POST("/api/engage/staff/submissions/{submission_id}/appeal", { params: sub(id), body: { upheld, resolution } }),
      ),
  };
}

/** Readers' takes that moderation held for a person, and appeals against rejected takes. */
export function Takes() {
  const { orgId = "" } = useParams();
  const { me, client } = useSession();
  const org = me.organizations.find((o) => o.id === orgId);
  const [queue, setQueue] = useState<QueuedTake[] | null>(null);
  const [appeals, setAppeals] = useState<Appeal[] | null>(null);
  const [off, setOff] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const api = takesApi(client, orgId);
  const allowed = !!org && canReviewTakes(org.role);

  const load = useCallback(() => {
    if (!allowed) return;
    const fail = (e: unknown) =>
      e instanceof ApiError && e.status === 404 && e.type === "http_error" ? setOff(true) : setErr((e as Error).message);
    api.queue().then(setQueue, fail);
    api.appeals().then(setAppeals, fail);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [client, orgId, allowed]);
  useEffect(load, [load]);

  if (!org) return <p>Organization not found.</p>;
  if (!allowed) return <p>Only owners and admins of {org.name} review readers' takes.</p>;

  const act = async (fn: () => Promise<unknown>, done: string) => {
    setErr(null);
    setNotice(null);
    try {
      await fn();
      setNotice(done);
      load();
    } catch (x) {
      setErr((x as Error).message);
    }
  };

  const story = (itemId: string) => <Link to={`/orgs/${orgId}/stories/${itemId}`}>the story</Link>;

  return (
    <section>
      <h1>Readers' takes</h1>
      <p>
        <Link to={`/orgs/${orgId}`}>Back to {org.name}</Link>
      </p>
      {off && <p role="note">Readers' takes aren't set up on this server. They need an AI provider for moderation.</p>}
      {err && <p role="alert">{err}</p>}
      {notice && <p role="status">{notice}</p>}
      {!off && (
        <>
          <h2>Held for review</h2>
          <p>Moderation wasn't sure about these. Accepting publishes a take and pays its points; a rejection's reason is shown to the author.</p>
          {queue?.length === 0 && <p>Nothing is waiting.</p>}
          <ul>
            {queue?.map((t) => (
              <QueuedRow
                key={t.id}
                take={t}
                story={story(t.item_id)}
                onAccept={() => act(() => api.review(t.id, true), "Take accepted and published.")}
                onReject={(note) => act(() => api.review(t.id, false, note), "Take rejected. The author sees your reason.")}
              />
            ))}
          </ul>
          <h2>Appeals</h2>
          <p>Deciding here also closes the appeal in the complaints desk, with the same text.</p>
          {appeals?.length === 0 && <p>No open appeals.</p>}
          <ul>
            {appeals?.map((a) => (
              <AppealRow
                key={a.id}
                appeal={a}
                story={story(a.item_id)}
                complaint={<Link to={`/orgs/${orgId}/complaints/${a.complaint_id}`}>{a.reference}</Link>}
                onDecide={(upheld, text) =>
                  act(
                    () => api.decide(a.id, upheld, text),
                    upheld ? "Appeal upheld. The take is published." : "Appeal turned down. The take stays rejected.",
                  )
                }
              />
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

function QueuedRow({
  take,
  story,
  onAccept,
  onReject,
}: {
  take: QueuedTake;
  story: React.ReactNode;
  onAccept: () => void;
  onReject: (note: string) => void;
}) {
  const [note, setNote] = useState("");
  const scores = scoreLine(take.scores);
  return (
    <li>
      <p>
        <strong>{take.side}</strong> on {story}: {take.body}
      </p>
      {take.reasons.length > 0 && <p>Held because: {take.reasons.map(String).join("; ")}</p>}
      {scores && <p><small>Scores: {scores}</small></p>}
      <button onClick={onAccept}>Accept</button>{" "}
      <label>
        Reason for the author{" "}
        <input value={note} onChange={(e) => setNote(e.target.value)} maxLength={1000} size={40} />
      </label>{" "}
      <button onClick={() => onReject(note.trim())} disabled={!note.trim()}>
        Reject
      </button>
    </li>
  );
}

function AppealRow({
  appeal,
  story,
  complaint,
  onDecide,
}: {
  appeal: Appeal;
  story: React.ReactNode;
  complaint: React.ReactNode;
  onDecide: (upheld: boolean, resolution: string) => void;
}) {
  const [text, setText] = useState("");
  return (
    <li>
      <p>
        <strong>{appeal.side}</strong> on {story}: {appeal.body}
      </p>
      <p>Rejected because: {appeal.reasons.map(String).join("; ") || "no reason recorded"}</p>
      <p>
        The reader says: {readerMessage(appeal.appeal)} <small>({complaint}, {new Date(appeal.appealed_at).toLocaleDateString()})</small>
      </p>
      <label>
        Decision for the reader{" "}
        <input value={text} onChange={(e) => setText(e.target.value)} maxLength={3000} size={40} />
      </label>{" "}
      <button onClick={() => onDecide(true, text.trim())} disabled={!text.trim()}>
        Uphold and publish
      </button>{" "}
      <button onClick={() => onDecide(false, text.trim())} disabled={!text.trim()}>
        Keep rejected
      </button>
    </li>
  );
}
