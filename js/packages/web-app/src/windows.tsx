import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import type { Window } from "./cms";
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
  return (
    <section>
      <h1>Restricted-mode windows</h1>
      <p>
        While a window runs, stories of the blocked types cannot be published, and every story needs each listed
        check recorded before it can be. <Link to={`/orgs/${orgId}/stories`}>Stories</Link>
      </p>
      {error && <p role="alert">{error}</p>}
      {data && data.length === 0 && <p>No windows yet.</p>}
      {data && data.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>Name</th>
              <th>From</th>
              <th>To</th>
              <th>Region</th>
              <th>Blocked types</th>
              <th>Checks needed</th>
              <th>Status</th>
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

function status(w: Window): string {
  if (w.running) return "Running";
  return new Date(w.starts_at).getTime() > Date.now() ? "Upcoming" : "Ended";
}

function WindowRow({ w, reviewer, onDeleted }: { w: Window; reviewer: boolean; onDeleted: () => void }) {
  const { cms } = useCms();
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
      <td>{when(w.starts_at)}</td>
      <td>{when(w.ends_at)}</td>
      <td>{w.region ?? "Everywhere"}</td>
      <td>{w.block_types.join(", ") || "None"}</td>
      <td>{w.require_check.join(", ") || "None"}</td>
      <td>{status(w)}</td>
      {reviewer && (
        <td>
          {asking ? (
            <>
              Remove {w.name}? <button onClick={remove}>Remove</button>{" "}
              <button onClick={() => setAsking(false)}>Keep</button>
            </>
          ) : (
            <button onClick={() => setAsking(true)}>Remove…</button>
          )}
          {err && <span role="alert"> {err}</span>}
        </td>
      )}
    </tr>
  );
}

function NewWindow({ onCreated }: { onCreated: () => void }) {
  const { cms } = useCms();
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
      setErr("The window must end after it starts.");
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
    <form onSubmit={submit} aria-label="New window">
      <h2>New window</h2>
      <label>
        Name <input required maxLength={100} value={name} onChange={(e) => setName(e.target.value)} />
      </label>
      <label>
        From <input required type="datetime-local" value={from} onChange={(e) => setFrom(e.target.value)} />
      </label>
      <label>
        To <input required type="datetime-local" value={to} onChange={(e) => setTo(e.target.value)} />
      </label>
      <label>
        Region (optional, the region code stories carry){" "}
        <input maxLength={35} value={region} onChange={(e) => setRegion(e.target.value)} />
      </label>
      <label>
        Blocked story types (comma separated){" "}
        <input value={blocked} onChange={(e) => setBlocked(e.target.value)} />
      </label>
      <label>
        Checks needed before publishing (comma separated){" "}
        <input value={checks} onChange={(e) => setChecks(e.target.value)} />
      </label>
      <button type="submit">Start window</button>
      {err && <p role="alert">{err}</p>}
    </form>
  );
}
