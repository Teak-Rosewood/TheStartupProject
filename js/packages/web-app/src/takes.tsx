import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ApiError, unwrap, type ApiClient, type Schemas } from "@tsp/api-client";
import { useSession } from "./session";
import { rich, useI18n } from "./i18n";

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
  const { t } = useI18n();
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

  if (!org) return <p>{t("common.orgNotFound")}</p>;
  if (!allowed) return <p>{t("takes.ownersOnly", { org: org.name })}</p>;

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

  const story = (itemId: string) => <Link to={`/orgs/${orgId}/stories/${itemId}`}>{t("takes.story")}</Link>;

  return (
    <section>
      <h1>{t("takes.title")}</h1>
      <p>
        <Link to={`/orgs/${orgId}`}>{t("common.backTo", { name: org.name })}</Link>
      </p>
      {off && <p role="note">{t("takes.notSetUp")}</p>}
      {err && <p role="alert">{err}</p>}
      {notice && <p role="status">{notice}</p>}
      {!off && (
        <>
          <h2>{t("takes.held")}</h2>
          <p>{t("takes.heldIntro")}</p>
          {queue?.length === 0 && <p>{t("takes.nothing")}</p>}
          <ul>
            {queue?.map((q) => (
              <QueuedRow
                key={q.id}
                take={q}
                story={story(q.item_id)}
                onAccept={() => act(() => api.review(q.id, true), t("takes.accepted"))}
                onReject={(note) => act(() => api.review(q.id, false, note), t("takes.rejected"))}
              />
            ))}
          </ul>
          <h2>{t("takes.appeals")}</h2>
          <p>{t("takes.appealsIntro")}</p>
          {appeals?.length === 0 && <p>{t("takes.noAppeals")}</p>}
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
                    upheld ? t("takes.upheld") : t("takes.turnedDown"),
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
  const { t } = useI18n();
  const scores = scoreLine(take.scores);
  return (
    <li>
      <p>{rich(t("takes.onStory"), { side: <strong>{take.side}</strong>, story, body: take.body })}</p>
      {take.reasons.length > 0 && <p>{t("takes.heldBecause", { reasons: take.reasons.map(String).join("; ") })}</p>}
      {scores && <p><small>{t("takes.scores", { scores })}</small></p>}
      <button onClick={onAccept}>{t("takes.accept")}</button>{" "}
      <label>
        {t("takes.reasonForAuthor")}{" "}
        <input value={note} onChange={(e) => setNote(e.target.value)} maxLength={1000} size={40} />
      </label>{" "}
      <button onClick={() => onReject(note.trim())} disabled={!note.trim()}>
        {t("takes.reject")}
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
  const { t, date } = useI18n();
  return (
    <li>
      <p>{rich(t("takes.onStory"), { side: <strong>{appeal.side}</strong>, story, body: appeal.body })}</p>
      <p>{t("takes.rejectedBecause", { reasons: appeal.reasons.map(String).join("; ") || t("takes.noReason") })}</p>
      <p>
        {t("takes.readerSays", { message: readerMessage(appeal.appeal) })}{" "}
        <small>
          ({complaint}, {date(appeal.appealed_at)})
        </small>
      </p>
      <label>
        {t("takes.decision")}{" "}
        <input value={text} onChange={(e) => setText(e.target.value)} maxLength={3000} size={40} />
      </label>{" "}
      <button onClick={() => onDecide(true, text.trim())} disabled={!text.trim()}>
        {t("takes.uphold")}
      </button>{" "}
      <button onClick={() => onDecide(false, text.trim())} disabled={!text.trim()}>
        {t("takes.keepRejected")}
      </button>
    </li>
  );
}
