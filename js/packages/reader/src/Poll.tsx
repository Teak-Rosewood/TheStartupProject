import { useCallback, useEffect, useId, useState } from "react";
import type { Axis, Poll, PollActions, PollAggregate, PollAnswerResult, PollPhase } from "./types.js";

export const POLL_LABELS = {
  answer: "Answer",
  sending: "Sending…",
  before: "Before you read: where do you stand?",
  after: "Now that you have read it: where do you stand?",
  yourAnswer: "Your answer",
  moved: "You moved",
  didNotMove: "You did not move",
  needsBefore: "This poll asked for your view before reading, so it cannot record one after.",
  notOpen: "This poll is not open.",
  results: "How readers answered",
  beforeReading: "Before reading",
  afterReading: "After reading",
  withheld: (k: number) => `Results appear once ${k} readers have answered.`,
  meanShift: (n: number) => `Average shift across ${n} readers`,
  failed: "That did not work. Please try again.",
};
export type PollLabels = typeof POLL_LABELS;

const axisOf = (poll: Poll, name: "x" | "y"): Axis | undefined => {
  const a = poll.axes[name] as Partial<Axis> | undefined;
  if (!a || typeof a.min !== "number" || typeof a.max !== "number") return undefined;
  return a as Axis;
};
const mid = (a: Axis) => {
  const step = a.step ?? 1;
  return Math.round((a.min + a.max) / 2 / step) * step;
};
const fmt = (n: number) => (Number.isInteger(n) ? String(n) : n.toFixed(1));
const signed = (n: number) => (n > 0 ? `+${fmt(n)}` : fmt(n));

/** Whether the poll takes answers at `now`. */
export function isOpen(poll: Poll, now: Date = new Date()): boolean {
  if (poll.opens_at && now < new Date(poll.opens_at)) return false;
  if (poll.closes_at && now >= new Date(poll.closes_at)) return false;
  return true;
}

export interface PollCardProps {
  poll: Poll;
  /** Which answer this card asks for: 'before' at the top of the article, 'after' at its end. */
  phase: PollPhase;
  actions: PollActions;
  /** Called after an answer is saved, so the page can update the poll (see `usePolls`). */
  onAnswered?: (poll: Poll, phase: PollPhase, x: number, y: number | null, result: PollAnswerResult) => void;
  /** Show how readers answered once this reader is done (default true on the 'after' card). */
  showResults?: boolean;
  now?: Date;
  labels?: Partial<PollLabels>;
}

/**
 * A position poll on one or two axes. The reader answers once before reading and once after;
 * answers are final, and the results stay hidden until enough people answered (the API decides).
 */
export function PollCard({ poll, phase, actions, onAnswered, showResults, now, labels }: PollCardProps) {
  const l = { ...POLL_LABELS, ...labels };
  const x = axisOf(poll, "x");
  const y = poll.kind === "scale2d" ? axisOf(poll, "y") : undefined;
  const [vx, setVx] = useState(() => (x ? mid(x) : 0));
  const [vy, setVy] = useState(() => (y ? mid(y) : 0));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const titleId = useId();

  if (!x || (poll.kind === "scale2d" && !y)) return null;
  const mine = poll.mine[phase];
  const beforeRequired = poll.axes.before_required !== false;
  const blocked = phase === "after" && !mine && !poll.mine.before && beforeRequired;
  const open = isOpen(poll, now);
  const done = !!mine || blocked || !open;
  const results = showResults ?? phase === "after";

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      const yy = y ? vy : null;
      const res = await actions.answer(poll.id, phase, vx, yy);
      onAnswered?.(poll, phase, vx, yy, res);
    } catch (e) {
      setError((e as Error).message || l.failed);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className={`tsp-reader-poll tsp-reader-poll-${phase}`} aria-labelledby={titleId}>
      <h2 id={titleId}>{phase === "before" ? l.before : l.after}</h2>
      {!mine && blocked && <p>{l.needsBefore}</p>}
      {!mine && !blocked && !open && <p>{l.notOpen}</p>}
      {!done && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void submit();
          }}
        >
          <Slider axis={x} value={vx} onChange={setVx} />
          {y && <Slider axis={y} value={vy} onChange={setVy} />}
          <button type="submit" disabled={busy}>
            {busy ? l.sending : l.answer}
          </button>
          {error && <p role="alert">{error}</p>}
        </form>
      )}
      {mine && (
        <p className="tsp-reader-poll-mine">
          {l.yourAnswer}: {x.label ? `${x.label} ` : ""}
          {fmt(mine.x)}
          {y && mine.y != null && `, ${y.label ? `${y.label} ` : ""}${fmt(mine.y)}`}
        </p>
      )}
      {poll.shift && (
        <p className="tsp-reader-poll-shift">
          {poll.shift[0] === 0 && (poll.shift[1] ?? 0) === 0
            ? l.didNotMove
            : `${l.moved} ${signed(poll.shift[0])}${poll.shift[1] != null ? `, ${signed(poll.shift[1])}` : ""}`}
        </p>
      )}
      {results && done && <PollResults poll={poll} actions={actions} labels={l} />}
    </section>
  );
}

function Slider({ axis, value, onChange }: { axis: Axis; value: number; onChange: (v: number) => void }) {
  const id = useId();
  return (
    <div className="tsp-reader-slider">
      <label htmlFor={id}>{axis.label ?? ""}</label>
      <div>
        {axis.min_label && <span aria-hidden="true">{axis.min_label}</span>}
        <input
          id={id}
          type="range"
          min={axis.min}
          max={axis.max}
          step={axis.step ?? 1}
          value={value}
          aria-valuetext={`${fmt(value)}${value === axis.min && axis.min_label ? ` (${axis.min_label})` : ""}${value === axis.max && axis.max_label ? ` (${axis.max_label})` : ""}`}
          onChange={(e) => onChange(Number(e.target.value))}
        />
        {axis.max_label && <span aria-hidden="true">{axis.max_label}</span>}
        <output htmlFor={id}>{fmt(value)}</output>
      </div>
    </div>
  );
}

/** How everyone answered, from `GET /api/engage/polls/{id}/aggregate`. */
export function PollResults({ poll, actions, labels }: { poll: Poll; actions: PollActions; labels?: Partial<PollLabels> }) {
  const l = { ...POLL_LABELS, ...labels };
  const [agg, setAgg] = useState<PollAggregate | null>(null);
  const answered = `${!!poll.mine.before}${!!poll.mine.after}`;
  useEffect(() => {
    let live = true;
    actions.aggregate(poll.id).then(
      (a) => live && setAgg(a),
      () => live && setAgg(null),
    );
    return () => {
      live = false;
    };
  }, [actions, poll.id, answered]);
  if (!agg) return null;
  const x = axisOf(poll, "x")!;
  return (
    <div className="tsp-reader-poll-results">
      <h3>{l.results}</h3>
      {!agg.before && !agg.after && <p>{l.withheld(agg.min_k)}</p>}
      {agg.before && <Histogram title={l.beforeReading} data={agg.before} axis={x} />}
      {agg.after && <Histogram title={l.afterReading} data={agg.after} axis={x} />}
      {agg.mean_shift && (
        <p>
          {l.meanShift(agg.mean_shift.n)}: {signed(agg.mean_shift.dx)}
          {agg.mean_shift.dy != null && `, ${signed(agg.mean_shift.dy)}`}
        </p>
      )}
    </div>
  );
}

function Histogram({ title, data, axis }: { title: string; data: number[] | number[][]; axis: Axis }) {
  // Two-axis polls come back as rows of y by columns of x; the bars show x, summed over y.
  const counts = (data as (number | number[])[]).every(Array.isArray)
    ? (data as number[][]).reduce<number[]>((acc, row) => row.map((v, i) => v + (acc[i] ?? 0)), [])
    : (data as number[]);
  const total = counts.reduce((a, b) => a + b, 0) || 1;
  const width = (axis.max - axis.min) / counts.length;
  return (
    <figure className="tsp-reader-histogram">
      <figcaption>{title}</figcaption>
      <ul>
        {counts.map((n, i) => {
          const pct = Math.round((n / total) * 100);
          const lo = axis.min + i * width;
          return (
            <li key={i} aria-label={`${fmt(lo)} to ${fmt(lo + width)}: ${pct}%`}>
              <span className="tsp-reader-bar" style={{ width: `${pct}%` }} />
              <span>{pct}%</span>
            </li>
          );
        })}
      </ul>
    </figure>
  );
}

export interface PollsState {
  polls: Poll[] | null;
  error: Error | null;
  /** Records a saved answer on the poll, so a 'before' card and an 'after' card stay in step. */
  answered: (poll: Poll, phase: PollPhase, x: number, y: number | null, result: PollAnswerResult) => void;
}

/**
 * Loads an item's polls once for the page (a signed-in reader is needed), so the 'before' and
 * 'after' cards share them.
 */
export function usePolls(api: { polls(itemId: string): Promise<Poll[]> }, itemId: string): PollsState {
  const [polls, setPolls] = useState<Poll[] | null>(null);
  const [error, setError] = useState<Error | null>(null);
  useEffect(() => {
    let live = true;
    setPolls(null);
    setError(null);
    api.polls(itemId).then(
      (p) => live && setPolls(p),
      (e: Error) => live && setError(e),
    );
    return () => {
      live = false;
    };
  }, [api, itemId]);
  const answered = useCallback<PollsState["answered"]>((poll, phase, x, y, result) => {
    const at = new Date().toISOString();
    setPolls((ps) =>
      (ps ?? []).map((p) => (p.id === poll.id ? { ...p, shift: result.shift, mine: { ...p.mine, [phase]: { x, y, at } } } : p)),
    );
  }, []);
  return { polls, error, answered };
}

/** Every poll on an item for one phase, from `usePolls`. */
export function PollList({
  state,
  phase,
  actions,
  labels,
}: {
  state: PollsState;
  phase: PollPhase;
  actions: PollActions;
  labels?: Partial<PollLabels>;
}) {
  return (
    <>
      {(state.polls ?? []).map((p) => (
        <PollCard key={p.id} poll={p} phase={phase} actions={actions} onAnswered={state.answered} labels={labels} />
      ))}
    </>
  );
}
