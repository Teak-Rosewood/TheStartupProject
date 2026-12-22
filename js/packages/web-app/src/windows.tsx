import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import type { Window } from "./cms";
import { useI18n } from "./i18n";
import type { I18n } from "./i18n/translate";
import { message, useAsync, useCms, when } from "./stories";

/** "a, b , c" to ["a", "b", "c"], dropping empty entries. */
export const splitList = (text: string) =>
  text
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);

/** A `datetime-local` value (the browser's own time zone) as an ISO time with its offset. */
const iso = (local: string) => new Date(local).toISOString();

/**
 * Restricted-mode windows: periods such as an election in which extra publishing rules apply.
 * Everyone who edits sees them; owners and admins start and remove them.
 */
export function Windows() {
  const { orgId, cms, reviewer } = useCms();
  const { data, error, reload } = useAsync(() => cms.windows(), [cms]);
  const { t } = useI18n();
  return (
    <section>
      <h1>{t("windows.title")}</h1>
      <p>
        {t("windows.intro")} <Link to={`/orgs/${orgId}/stories`}>{t("windows.stories")}</Link>
      </p>
      {error && <p role="alert">{error}</p>}
      {data && data.length === 0 && <p>{t("windows.none")}</p>}
      {data && data.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>{t("windows.name")}</th>
              <th>{t("windows.from")}</th>
              <th>{t("windows.to")}</th>
              <th>{t("windows.region")}</th>
              <th>{t("windows.blockedTypes")}</th>
              <th>{t("windows.checks")}</th>
              <th>{t("windows.status")}</th>
              {reviewer && <th />}
            </tr>
          </thead>
          <tbody>
            {data.map((w) => (
              <WindowRow key={w.name} w={w} reviewer={reviewer} onDeleted={reload} />
            ))}
          </tbody>
        </table>
      )}
      {reviewer && <NewWindow onCreated={reload} />}
    </section>
  );
}

function status(w: Window, { t }: I18n): string {
  if (w.running) return t("windows.running");
  return new Date(w.starts_at).getTime() > Date.now() ? t("windows.upcoming") : t("windows.ended");
}

function WindowRow({ w, reviewer, onDeleted }: { w: Window; reviewer: boolean; onDeleted: () => void }) {
  const { cms } = useCms();
  const i18n = useI18n();
  const { t } = i18n;
  const [asking, setAsking] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const remove = async () => {
    setErr(null);
    try {
      await cms.deleteWindow(w.name);
      onDeleted();
    } catch (e) {
      setErr(message(e));
    }
  };
  return (
    <tr>
      <td>{w.name}</td>
      <td>{when(w.starts_at, i18n)}</td>
      <td>{when(w.ends_at, i18n)}</td>
      <td>{w.region ?? t("windows.everywhere")}</td>
      <td>{w.block_types.join(", ") || t("windows.noValue")}</td>
      <td>{w.require_check.join(", ") || t("windows.noValue")}</td>
      <td>{status(w, i18n)}</td>
      {reviewer && (
        <td>
          {asking ? (
            <>
              {t("windows.removeAsk", { name: w.name })} <button onClick={remove}>{t("common.remove")}</button>{" "}
              <button onClick={() => setAsking(false)}>{t("common.keep")}</button>
            </>
          ) : (
            <button onClick={() => setAsking(true)}>{t("common.removeAsk")}</button>
          )}
          {err && <span role="alert"> {err}</span>}
        </td>
      )}
    </tr>
  );
}

function NewWindow({ onCreated }: { onCreated: () => void }) {
  const { cms } = useCms();
  const { t } = useI18n();
  const [name, setName] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [region, setRegion] = useState("");
  const [blocked, setBlocked] = useState("");
  const [checks, setChecks] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setErr(null);
    if (new Date(to) <= new Date(from)) {
      setErr(t("windows.badDates"));
      return;
    }
    try {
      await cms.createWindow({
        name: name.trim(),
        starts_at: iso(from),
        ends_at: iso(to),
        region: region.trim() || null,
        block_types: splitList(blocked),
        require_check: splitList(checks),
      });
      setName("");
      setFrom("");
      setTo("");
      setRegion("");
      setBlocked("");
      setChecks("");
      onCreated();
    } catch (e) {
      setErr(message(e));
    }
  };
  return (
    <form onSubmit={submit} aria-label={t("windows.new")}>
      <h2>{t("windows.new")}</h2>
      <label>
        {t("windows.name")} <input required maxLength={100} value={name} onChange={(e) => setName(e.target.value)} />
      </label>
      <label>
        {t("windows.from")} <input required type="datetime-local" value={from} onChange={(e) => setFrom(e.target.value)} />
      </label>
      <label>
        {t("windows.to")} <input required type="datetime-local" value={to} onChange={(e) => setTo(e.target.value)} />
      </label>
      <label>
        {t("windows.regionHelp")}{" "}
        <input maxLength={35} value={region} onChange={(e) => setRegion(e.target.value)} />
      </label>
      <label>
        {t("windows.blockedHelp")}{" "}
        <input value={blocked} onChange={(e) => setBlocked(e.target.value)} />
      </label>
      <label>
        {t("windows.checksHelp")}{" "}
        <input value={checks} onChange={(e) => setChecks(e.target.value)} />
      </label>
      <button type="submit">{t("windows.start")}</button>
      {err && <p role="alert">{err}</p>}
    </form>
  );
}
