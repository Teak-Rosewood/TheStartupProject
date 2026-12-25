import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { formatDate } from "./format.js";
import type { Eligibility, Take, TakeActions } from "./types.js";

export interface Side {
  /** What the API stores, e.g. `for`. */
  value: string;
  /** What readers see, e.g. `Agree`. */
  label: string;
}

export const TAKES_LABELS = {
  title: "Readers' takes",
  all: "All",
  empty: "No takes yet.",
  more: "Show more",
  points: (n: number) => `${n} points`,
  write: "Add your take",
  side: "Your side",
  body: "Your take",
  submit: "Send for review",
  sending: "Sending…",
  pending: "Thanks. Your take is being reviewed and will appear here if it is accepted.",
  signIn: "Sign in to add your take.",
  failed: "That did not work. Please try again.",
  reasons: {
    not_signed_in: "Sign in to add your take.",
    not_subscribed: "Takes are open to subscribers.",
    onboarding_incomplete: "Finish setting up your account to add a take.",
    not_read: "Read the article to the end to add your take.",
  } as Record<string, string>,
};
export type TakesLabels = typeof TAKES_LABELS;

export interface TakesProps {
  itemId: string;
  actions: TakeActions;
  /** The sides a reader can pick, in order. */
  sides: Side[];
  /** False when nobody is signed in: the list still shows, the form becomes a sign-in prompt. */
  signedIn?: boolean;
  /** Shown instead of the sign-in text when signed out (a sign-in button, say). */
  signInPrompt?: ReactNode;
  pageSize?: number;
  /** Bump to check eligibility again, e.g. after the reading receipt says the item was read. */
  eligibilityKey?: unknown;
  lang?: string;
  labels?: Partial<TakesLabels>;
}

/**
 * Accepted takes on an item, by side and newest first, and a form to add one. Takes have no
 * replies by design; a new take goes through moderation before anyone else sees it.
 */
export function Takes({
  itemId,
  actions,
  sides,
  signedIn = true,
  signInPrompt,
  pageSize = 20,
  eligibilityKey,
  lang,
  labels,
}: TakesProps) {
  const l = { ...TAKES_LABELS, ...labels };
  const [side, setSide] = useState<string | undefined>(undefined);
  const [items, setItems] = useState<Take[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const titleId = useId();
  const latest = useRef(0);

  const load = useCallback(
    async (offset: number) => {
      // Only the newest request may draw: an older, slower answer is for another side or article.
      const request = ++latest.current;
      setLoading(true);
      setError(null);
      if (!offset) setItems([]);
      try {
        const page = await actions.takes(itemId, { side, limit: pageSize, offset });
        if (request !== latest.current) return;
        setItems((prev) => (offset ? [...prev, ...page.items] : page.items));
        setTotal(page.total);
      } catch (e) {
        if (request !== latest.current) return;
        setTotal(0);
        setError((e as Error).message || l.failed);
      } finally {
        if (request === latest.current) setLoading(false);
      }
    },
    [actions, itemId, side, pageSize],
  );

  useEffect(() => {
    void load(0);
  }, [load]);

  const label = (v: string) => sides.find((s) => s.value === v)?.label ?? v;

  return (
    <section className="tsp-reader-takes" aria-labelledby={titleId}>
      <h2 id={titleId}>{l.title}</h2>
      {sides.length > 1 && (
        <div className="tsp-reader-filters" role="group" aria-label={l.side}>
          <button type="button" aria-pressed={side === undefined} onClick={() => setSide(undefined)}>
            {l.all}
          </button>
          {sides.map((s) => (
            <button key={s.value} type="button" aria-pressed={side === s.value} onClick={() => setSide(s.value)}>
              {s.label}
            </button>
          ))}
        </div>
      )}
      {error && <p role="alert">{error}</p>}
      {!loading && !error && items.length === 0 && <p>{l.empty}</p>}
      <ul className="tsp-reader-take-list">
        {items.map((t) => (
          <li key={t.id} className="tsp-reader-take">
            <p className="tsp-reader-take-meta">
              <span className={`tsp-reader-side tsp-reader-side-${t.side}`}>{label(t.side)}</span>{" "}
              <strong>{t.author}</strong>
              {t.points > 0 && <span> · {l.points(t.points)}</span>}
              {t.at && (
                <span>
                  {" "}
                  · <time dateTime={t.at}>{formatDate(t.at, lang)}</time>
                </span>
              )}
            </p>
            <p className="tsp-reader-take-body">{t.body}</p>
          </li>
        ))}
      </ul>
      {items.length < total && (
        <button type="button" disabled={loading} onClick={() => void load(items.length)}>
          {l.more}
        </button>
      )}
      {signedIn ? (
        <TakeForm key={itemId} itemId={itemId} actions={actions} sides={sides} eligibilityKey={eligibilityKey} labels={l} />
      ) : (
        <div className="tsp-reader-signin">{signInPrompt ?? <p>{l.signIn}</p>}</div>
      )}
    </section>
  );
}

function TakeForm({
  itemId,
  actions,
  sides,
  eligibilityKey,
  labels: l,
}: {
  itemId: string;
  actions: TakeActions;
  sides: Side[];
  eligibilityKey?: unknown;
  labels: TakesLabels;
}) {
  const [elig, setElig] = useState<Eligibility | null>(null);
  const [side, setSide] = useState(sides[0]?.value ?? "");
  const [body, setBody] = useState("");
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const bodyId = useId();

  useEffect(() => {
    let live = true;
    actions.eligibility(itemId).then(
      (e) => live && setElig(e),
      () => live && setElig(null),
    );
    return () => {
      live = false;
    };
  }, [actions, itemId, eligibilityKey]);

  if (sent) return <p role="status">{l.pending}</p>;
  if (!elig) return null;
  if (!elig.ok) {
    return (
      <div className="tsp-reader-take-blocked">
        {elig.reasons.map((r) => (
          <p key={r}>{l.reasons[r] ?? r}</p>
        ))}
      </div>
    );
  }

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      await actions.submitTake(itemId, side, body.trim());
      setSent(true);
    } catch (e) {
      setError((e as Error).message || l.failed);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      className="tsp-reader-take-form"
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
    >
      <h3>{l.write}</h3>
      <fieldset>
        <legend>{l.side}</legend>
        {sides.map((s) => (
          <label key={s.value}>
            <input type="radio" name="side" value={s.value} checked={side === s.value} onChange={() => setSide(s.value)} />{" "}
            {s.label}
          </label>
        ))}
      </fieldset>
      <label htmlFor={bodyId}>{l.body}</label>
      <textarea id={bodyId} value={body} maxLength={5000} required onChange={(e) => setBody(e.target.value)} />
      <button type="submit" disabled={busy || !body.trim() || !side}>
        {busy ? l.sending : l.submit}
      </button>
      {error && <p role="alert">{error}</p>}
    </form>
  );
}
