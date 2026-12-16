import { useState, type FormEvent } from "react";
import { useCms, useAsync, ItemTable, PAGE_SIZE, CORRECTION_KINDS, when, message } from "./stories";
import type { ItemOut } from "./cms";

const LIFECYCLE_LABELS: Record<string, string> = {
  open: "Not reviewed yet",
  living: "Kept up to date",
  frozen: "Frozen (no longer updated)",
};

/** Published stories whose review date has passed, the longest overdue first. */
export function DueReviews() {
  const { orgId, cms, reviewer } = useCms();
  const [offset, setOffset] = useState(0);
  const { data, error } = useAsync(() => cms.list({ reviewDue: true, limit: PAGE_SIZE, offset }), [cms, offset]);
  return (
    <section>
      <h1>Due for review</h1>
      <p>
        Each published story comes up for review after a while. Keep it up to date or freeze it; a story nobody reviews
        freezes by itself after a grace period.
      </p>
      {!reviewer && <p>Only owners and admins of this organization can decide reviews.</p>}
      {error && <p role="alert">{error}</p>}
      {data && (
        <ItemTable
          page={data}
          offset={offset}
          setOffset={setOffset}
          link={(id) => `/orgs/${orgId}/stories/${id}/review`}
          empty="No published story is due for review."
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
    if (decision === "frozen" && !reviewReason.trim()) return setErr("Say why the story is frozen; readers see it.");
    void run(() => cms.decideReview(item.id, decision, reviewReason), decision === "living" ? "Review recorded." : "Story frozen.", () =>
      setReviewReason(""),
    );
  };
  const unfreeze = (e: FormEvent) => {
    e.preventDefault();
    void run(() => cms.unfreeze(item.id, reviewReason), "Story unfrozen.", () => setReviewReason(""));
  };
  const addNote = (e: FormEvent) => {
    e.preventDefault();
    void run(() => cms.addNote(item.id, kind, note), "Note added for readers.", () => setNote(""));
  };
  const unpublish = (e: FormEvent) => {
    e.preventDefault();
    void run(() => cms.unpublish(item.id, unpublishReason), "Story unpublished.", () => setUnpublishReason(""));
  };

  const frozen = item.lifecycle === "frozen";
  const overdue = !!item.review_due_at && new Date(item.review_due_at).getTime() <= Date.now();
  return (
    <section className="lifecycle">
      <h2>After publishing</h2>
      <p>
        {LIFECYCLE_LABELS[item.lifecycle] ?? item.lifecycle}
        {frozen && item.frozen_at && (
          <>
            {" "}
            since {when(item.frozen_at)}
            {item.frozen_reason && <>: {item.frozen_reason}</>}
          </>
        )}
        {!frozen && item.review_due_at && (
          <>
            {" "}
            · review {overdue ? "was due" : "due"} {when(item.review_due_at)}
          </>
        )}
      </p>
      {err && <p role="alert">{err}</p>}
      {done && <p role="status">{done}</p>}
      {reviewer && !frozen && (
        <div className="actions">
          <label>
            Review note <textarea value={reviewReason} onChange={(e) => setReviewReason(e.target.value)} />
          </label>
          <button type="button" disabled={busy} onClick={decide("living")}>
            Keep up to date
          </button>
          <button type="button" disabled={busy} onClick={decide("frozen")}>
            Freeze
          </button>
        </div>
      )}
      {reviewer && frozen && (
        <form className="actions" onSubmit={unfreeze}>
          <label>
            Why unfreeze <textarea value={reviewReason} onChange={(e) => setReviewReason(e.target.value)} required />
          </label>
          <button disabled={busy}>Unfreeze</button>
        </form>
      )}
      {reviewer && (
        <form className="actions" onSubmit={addNote}>
          <label>
            Note kind{" "}
            <select value={kind} onChange={(e) => setKind(e.target.value)}>
              {CORRECTION_KINDS.map((k) => (
                <option key={k}>{k}</option>
              ))}
            </select>
          </label>
          <label>
            Note for readers <textarea value={note} onChange={(e) => setNote(e.target.value)} required />
          </label>
          <button disabled={busy}>Add note</button>
        </form>
      )}
      {reviewer && (
        <form className="actions" onSubmit={unpublish}>
          <label>
            Why unpublish{" "}
            <textarea value={unpublishReason} onChange={(e) => setUnpublishReason(e.target.value)} required />
          </label>
          <button disabled={busy}>Unpublish</button>
        </form>
      )}
    </section>
  );
}
