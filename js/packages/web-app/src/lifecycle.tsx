import { useState, type FormEvent } from "react";
import { useCms, useAsync, ItemTable, PAGE_SIZE, CORRECTION_KINDS, when, message } from "./stories";
import type { ItemOut } from "./cms";
import { useI18n } from "./i18n";

/** Published stories whose review date has passed, the longest overdue first. */
export function DueReviews() {
  const { orgId, cms, reviewer } = useCms();
  const { t } = useI18n();
  const [offset, setOffset] = useState(0);
  const { data, error } = useAsync(() => cms.list({ reviewDue: true, limit: PAGE_SIZE, offset }), [cms, offset]);
  return (
    <section>
      <h1>{t("due.title")}</h1>
      <p>{t("due.intro")}</p>
      {!reviewer && <p>{t("due.ownersOnly")}</p>}
      {error && <p role="alert">{error}</p>}
      {data && (
        <ItemTable
          page={data}
          offset={offset}
          setOffset={setOffset}
          link={(id) => `/orgs/${orgId}/stories/${id}/review`}
          empty={t("due.empty")}
        />
      )}
    </section>
  );
}

/**
 * What a reviewer can do with a published story: decide its review, unfreeze it, add a note for
 * readers without a new version, or unpublish it. `onChange` reloads the story after each action.
 */
export function PublishedActions({ item, onChange }: { item: ItemOut; onChange: () => void }) {
  const { cms, reviewer } = useCms();
  const i18n = useI18n();
  const { t, label } = i18n;
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [reviewReason, setReviewReason] = useState("");
  const [kind, setKind] = useState<string>(CORRECTION_KINDS[0]);
  const [note, setNote] = useState("");
  const [unpublishReason, setUnpublishReason] = useState("");

  const run = async (fn: () => Promise<unknown>, after: string, reset: () => void) => {
    setBusy(true);
    setErr(null);
    setDone(null);
    try {
      await fn();
      reset();
      setDone(after);
      onChange();
    } catch (e) {
      setErr(message(e));
    } finally {
      setBusy(false);
    }
  };
  const decide = (decision: "living" | "frozen") => () => {
    if (decision === "frozen" && !reviewReason.trim()) return setErr(t("after.sayWhy"));
    void run(() => cms.decideReview(item.id, decision, reviewReason), decision === "living" ? t("after.recorded") : t("after.frozen"), () =>
      setReviewReason(""),
    );
  };
  const unfreeze = (e: FormEvent) => {
    e.preventDefault();
    void run(() => cms.unfreeze(item.id, reviewReason), t("after.unfrozen"), () => setReviewReason(""));
  };
  const addNote = (e: FormEvent) => {
    e.preventDefault();
    void run(() => cms.addNote(item.id, kind, note), t("after.noteAdded"), () => setNote(""));
  };
  const unpublish = (e: FormEvent) => {
    e.preventDefault();
    void run(() => cms.unpublish(item.id, unpublishReason), t("after.unpublished"), () => setUnpublishReason(""));
  };

  const frozen = item.lifecycle === "frozen";
  const overdue = !!item.review_due_at && new Date(item.review_due_at).getTime() <= Date.now();
  return (
    <section className="lifecycle">
      <h2>{t("after.title")}</h2>
      <p>
        {label("lifecycle", item.lifecycle)}
        {frozen && item.frozen_at && (
          <>
            {" "}
            {t("after.since", { when: when(item.frozen_at, i18n) })}
            {item.frozen_reason && <>: {item.frozen_reason}</>}
          </>
        )}
        {!frozen && item.review_due_at && (
          <>
            {" "}
            · {t(overdue ? "after.reviewWasDue" : "after.reviewDue", { when: when(item.review_due_at, i18n) })}
          </>
        )}
      </p>
      {err && <p role="alert">{err}</p>}
      {done && <p role="status">{done}</p>}
      {reviewer && !frozen && (
        <div className="actions">
          <label>
            {t("after.reviewNote")} <textarea value={reviewReason} onChange={(e) => setReviewReason(e.target.value)} />
          </label>
          <button type="button" disabled={busy} onClick={decide("living")}>
            {t("after.keep")}
          </button>
          <button type="button" disabled={busy} onClick={decide("frozen")}>
            {t("after.freeze")}
          </button>
        </div>
      )}
      {reviewer && frozen && (
        <form className="actions" onSubmit={unfreeze}>
          <label>
            {t("after.whyUnfreeze")} <textarea value={reviewReason} onChange={(e) => setReviewReason(e.target.value)} required />
          </label>
          <button disabled={busy}>{t("after.unfreeze")}</button>
        </form>
      )}
      {reviewer && (
        <form className="actions" onSubmit={addNote}>
          <label>
            {t("after.noteKind")}{" "}
            <select value={kind} onChange={(e) => setKind(e.target.value)}>
              {CORRECTION_KINDS.map((k) => (
                <option key={k} value={k}>
                  {label("correction", k)}
                </option>
              ))}
            </select>
          </label>
          <label>
            {t("after.noteForReaders")} <textarea value={note} onChange={(e) => setNote(e.target.value)} required />
          </label>
          <button disabled={busy}>{t("after.addNote")}</button>
        </form>
      )}
      {reviewer && (
        <form className="actions" onSubmit={unpublish}>
          <label>
            {t("after.whyUnpublish")}{" "}
            <textarea value={unpublishReason} onChange={(e) => setUnpublishReason(e.target.value)} required />
          </label>
          <button disabled={busy}>{t("after.unpublish")}</button>
        </form>
      )}
    </section>
  );
}
