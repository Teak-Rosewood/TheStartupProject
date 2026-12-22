import { useCallback, useEffect, useState, type FormEvent } from "react";
import { unwrap, type ApiClient, type Schemas } from "@tsp/api-client";
import { useSession } from "./session";
import { useI18n } from "./i18n";
import { english, type I18n } from "./i18n/translate";

export type Poll = Awaited<ReturnType<ReturnType<typeof pollsApi>["list"]>>[number];
export type Aggregate = Schemas["PollAggregate"];
export type NewPoll = Schemas["PollBody"];

interface AxisForm {
  label: string;
  min: string;
  max: string;
  minLabel: string;
  maxLabel: string;
}

const blankAxis = (label = ""): AxisForm => ({ label, min: "0", max: "10", minLabel: "", maxLabel: "" });

/** The `axes` the API stores: x (and y on a two-axis poll), plus `before_required: false` when asked. */
export function buildAxes(x: AxisForm, y: AxisForm | null, beforeRequired: boolean): Record<string, unknown> {
  const axis = (a: AxisForm) => ({
    label: a.label.trim(),
    min: Number(a.min),
    max: Number(a.max),
    ...(a.minLabel.trim() ? { min_label: a.minLabel.trim() } : {}),
    ...(a.maxLabel.trim() ? { max_label: a.maxLabel.trim() } : {}),
  });
  return { x: axis(x), ...(y ? { y: axis(y) } : {}), ...(beforeRequired ? {} : { before_required: false }) };
}

/** A local `datetime-local` value as an ISO time, or null when empty. */
const iso = (local: string) => (local ? new Date(local).toISOString() : null);

/** One line about an axis: "Support, 0 (against) to 10 (for)". */
export function describeAxis(a: unknown, { t }: I18n = english): string {
  const o = (a ?? {}) as { label?: string; min?: number; max?: number; min_label?: string; max_label?: string };
  const end = (n?: number, l?: string) => `${n ?? "?"}${l ? ` (${l})` : ""}`;
  return t("polls.axis", {
    label: o.label || t("polls.unlabelled"),
    low: end(o.min, o.min_label),
    high: end(o.max, o.max_label),
  });
}

/** How readers moved, or why it can't be shown yet: the API withholds results under `min_k` people. */
export function describeResults(a: Aggregate, { t }: I18n = english): string {
  const counts = t("polls.counts", { before: a.n_before, after: a.n_after });
  if (!a.mean_shift) return `${counts} ${t("polls.withheld", { needed: a.min_k })}`;
  const dir = (d: number) => (d === 0 ? t("polls.noChange") : `${d > 0 ? "+" : ""}${d.toFixed(2)}`);
  const { n, dx, dy } = a.mean_shift;
  const moved =
    dy == null
      ? t("polls.moved", { n, change: dir(dx) })
      : t("polls.movedTwo", { n, change: dir(dx), second: dir(dy) });
  return `${counts} ${moved}`;
}

export function pollsApi(client: ApiClient, orgId: string) {
  return {
    list: (itemId: string) =>
      unwrap(client.GET("/api/engage/polls", { params: { query: { org_id: orgId, item_id: itemId } } })),
    aggregate: (pollId: string) =>
      unwrap(client.GET("/api/engage/polls/{poll_id}/aggregate", { params: { path: { poll_id: pollId } } })),
    create: (body: NewPoll) =>
      unwrap(client.POST("/api/engage/staff/polls", { params: { header: { "x-org-id": orgId } }, body })),
  };
}

/** Position polls on a story: what readers are asked before and after reading, how they moved, and a form for a new one. */
export function ReaderPolls({ orgId, itemId }: { orgId: string; itemId: string }) {
  const { client } = useSession();
  const i18n = useI18n();
  const { t, dateTime } = i18n;
  const api = pollsApi(client, orgId);
  const [polls, setPolls] = useState<Poll[] | null>(null);
  const [results, setResults] = useState<Record<string, Aggregate>>({});
  const [err, setErr] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);

  const load = useCallback(() => {
    api.list(itemId).then(
      (ps) => {
        setPolls(ps);
        for (const p of ps)
          api.aggregate(p.id).then(
            (a) => setResults((r) => ({ ...r, [p.id]: a })),
            () => {},
          );
      },
      (e) => setErr((e as Error).message),
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [client, orgId, itemId]);
  useEffect(load, [load]);

  return (
    <div className="polls">
      <h2>{t("polls.title")}</h2>
      <p>{t("polls.intro")}</p>
      {err && <p role="alert">{err}</p>}
      {polls?.length === 0 && <p>{t("polls.none")}</p>}
      <ul>
        {polls?.map((p) => (
          <li key={p.id}>
            {describeAxis(p.axes.x, i18n)}
            {p.kind === "scale2d" && <> · {describeAxis(p.axes.y, i18n)}</>}
            {p.closes_at && <> · {t("polls.closes", { when: dateTime(p.closes_at) })}</>}
            <br />
            <small>{results[p.id] ? describeResults(results[p.id], i18n) : t("polls.loading")}</small>
          </li>
        ))}
      </ul>
      {adding ? (
        <PollForm
          onCancel={() => setAdding(false)}
          onSubmit={async (body) => {
            await api.create({ ...body, item_id: itemId });
            setAdding(false);
            load();
          }}
        />
      ) : (
        <button onClick={() => setAdding(true)}>{t("polls.add")}</button>
      )}
    </div>
  );
}

function AxisFields({ name, value, onChange }: { name: string; value: AxisForm; onChange: (a: AxisForm) => void }) {
  const { t } = useI18n();
  const set = (k: keyof AxisForm) => (e: React.ChangeEvent<HTMLInputElement>) => onChange({ ...value, [k]: e.target.value });
  return (
    <fieldset>
      <legend>{name}</legend>
      <label>
        {t("polls.question", { name })} <input value={value.label} onChange={set("label")} required maxLength={200} />
      </label>{" "}
      <label>
        {t("polls.lowest", { name })} <input type="number" value={value.min} onChange={set("min")} required />
      </label>{" "}
      <label>
        {t("polls.highest", { name })} <input type="number" value={value.max} onChange={set("max")} required />
      </label>{" "}
      <label>
        {t("polls.lowMeans", { name })} <input value={value.minLabel} onChange={set("minLabel")} maxLength={80} />
      </label>{" "}
      <label>
        {t("polls.highMeans", { name })} <input value={value.maxLabel} onChange={set("maxLabel")} maxLength={80} />
      </label>
    </fieldset>
  );
}

function PollForm({ onSubmit, onCancel }: { onSubmit: (b: Omit<NewPoll, "item_id">) => Promise<void>; onCancel: () => void }) {
  const [x, setX] = useState(blankAxis());
  const [y, setY] = useState(blankAxis());
  const [twoAxes, setTwoAxes] = useState(false);
  const [beforeRequired, setBeforeRequired] = useState(true);
  const [opensAt, setOpensAt] = useState("");
  const [closesAt, setClosesAt] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const { t } = useI18n();

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setErr(null);
    for (const a of twoAxes ? [x, y] : [x])
      if (Number(a.min) >= Number(a.max)) return setErr(t("polls.badScale"));
    if (opensAt && closesAt && closesAt <= opensAt) return setErr(t("polls.badDates"));
    setBusy(true);
    try {
      await onSubmit({
        kind: twoAxes ? "scale2d" : "scale1d",
        axes: buildAxes(x, twoAxes ? y : null, beforeRequired),
        opens_at: iso(opensAt),
        closes_at: iso(closesAt),
      });
    } catch (x) {
      setErr((x as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit}>
      <AxisFields name={t("polls.scale")} value={x} onChange={setX} />
      <label>
        <input type="checkbox" checked={twoAxes} onChange={(e) => setTwoAxes(e.target.checked)} /> {t("polls.askSecond")}
      </label>
      {twoAxes && <AxisFields name={t("polls.secondScale")} value={y} onChange={setY} />}
      <p>
        <label>
          <input type="checkbox" checked={!beforeRequired} onChange={(e) => setBeforeRequired(!e.target.checked)} />{" "}
          {t("polls.afterOnly")}
        </label>
      </p>
      <p>
        <label>
          {t("polls.opens")} <input type="datetime-local" value={opensAt} onChange={(e) => setOpensAt(e.target.value)} />
        </label>{" "}
        <label>
          {t("polls.closesAt")} <input type="datetime-local" value={closesAt} onChange={(e) => setClosesAt(e.target.value)} />
        </label>
      </p>
      {err && <p role="alert">{err}</p>}
      <button disabled={busy}>{t("polls.create")}</button>{" "}
      <button type="button" onClick={onCancel}>
        {t("common.cancel")}
      </button>
    </form>
  );
}
