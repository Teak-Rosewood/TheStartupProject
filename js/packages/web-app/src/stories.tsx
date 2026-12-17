import { useEffect, useMemo, useState, type FormEvent } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import {
  CmsApi,
  STATE_LABELS,
  canReview,
  failedChecks,
  type Block,
  type FailedCheck,
  type ItemDetail,
  type ItemPage,
  type ItemState,
  type Version,
} from "./cms";
import { useSession } from "./session";
import { PublishedActions } from "./lifecycle";
import { ReaderPolls } from "./polls";
import { Variants } from "./variants";

export const PAGE_SIZE = 25;
/** What a change to a published story is, for the public corrections log (tsp.cms KINDS). */
export const CORRECTION_KINDS = ["correction", "clarification", "update"] as const;
const FILTERS: ItemState[] = ["draft", "in_review", "approved", "scheduled", "published", "unpublished"];

export const when = (iso: string | null | undefined) => (iso ? new Date(iso).toLocaleString() : "");
export const message = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** The editor API for the organization in the URL, and whether the signed-in person reviews there. */
export function useCms(): { orgId: string; cms: CmsApi; reviewer: boolean; orgName: string } {
  const { orgId = "" } = useParams();
  const { client, me } = useSession();
  const org = me.organizations.find((o) => o.id === orgId);
  const cms = useMemo(() => new CmsApi(client, orgId), [client, orgId]);
  return { orgId, cms, reviewer: org ? canReview(org.role) : false, orgName: org?.name ?? "" };
}

export function useAsync<T>(fn: () => Promise<T>, deps: unknown[]) {
  const [data, setData] = useState<T>();
  const [error, setError] = useState<string | null>(null);
  const [n, setN] = useState(0);
  useEffect(() => {
    let live = true;
    setError(null);
    fn().then(
      (d) => live && setData(d),
      (e) => live && setError(message(e)),
    );
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, n]);
  return { data, error, reload: () => setN((x) => x + 1) };
}

export function StateBadge({ state }: { state: string }) {
  return <span className={`state state-${state}`}>{STATE_LABELS[state as ItemState] ?? state}</span>;
}

/** A table of items with paging; `link` says where each title goes. */
export function ItemTable({
  page,
  offset,
  setOffset,
  link,
  empty,
}: {
  page: ItemPage;
  offset: number;
  setOffset: (n: number) => void;
  link: (id: string) => string;
  empty: string;
}) {
  if (!page.items.length) return <p>{empty}</p>;
  const last = Math.min(offset + page.items.length, page.total);
  return (
    <>
      <table>
        <thead>
          <tr>
            <th>Title</th>
            <th>State</th>
            <th>Last saved</th>
          </tr>
        </thead>
        <tbody>
          {page.items.map((i) => (
            <tr key={i.id}>
              <td>
                <Link to={link(i.id)}>{i.title || <em>Untitled</em>}</Link> <small>{i.slug}</small>
              </td>
              <td>
                <StateBadge state={i.state} />
                {i.state === "scheduled" && i.publish_at && <small> {when(i.publish_at)}</small>}
              </td>
              <td>{when(i.updated_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="pager">
        {offset + 1} to {last} of {page.total}{" "}
        <button onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))} disabled={offset === 0}>
          Previous
        </button>{" "}
        <button onClick={() => setOffset(offset + PAGE_SIZE)} disabled={last >= page.total}>
          Next
        </button>
      </p>
    </>
  );
}

/** Every story of the organization, filterable by state (kept in the URL as ?state=). */
export function Stories() {
  const { orgId, cms } = useCms();
  const [params, setParams] = useSearchParams();
  const state = params.get("state") as ItemState | null;
  const [offset, setOffset] = useState(0);
  const { data, error } = useAsync(
    () => cms.list({ states: state ? [state] : undefined, limit: PAGE_SIZE, offset }),
    [cms, state, offset],
  );
  const pick = (s: ItemState | null) => {
    setOffset(0);
    setParams(s ? { state: s } : {});
  };
  return (
    <section>
      <h1>Stories</h1>
      <p>
        <Link to={`/orgs/${orgId}/stories/new`}>New story</Link> · <Link to={`/orgs/${orgId}/review`}>Review queue</Link> ·{" "}
        <Link to={`/orgs/${orgId}/review-due`}>Due for review</Link> · <Link to={`/orgs/${orgId}/complaints`}>Complaints</Link> ·{" "}
        <Link to={`/orgs/${orgId}/windows`}>Windows</Link>
      </p>
      <p className="filters" role="group" aria-label="Filter by state">
        <button aria-pressed={!state} onClick={() => pick(null)}>
          All
        </button>
        {FILTERS.map((s) => (
          <button key={s} aria-pressed={state === s} onClick={() => pick(s)}>
            {STATE_LABELS[s]}
          </button>
        ))}
      </p>
      {error && <p role="alert">{error}</p>}
      {data && (
        <ItemTable
          page={data}
          offset={offset}
          setOffset={setOffset}
          link={(id) => `/orgs/${orgId}/stories/${id}`}
          empty="No stories here yet."
        />
      )}
    </section>
  );
}

/** Stories waiting for a reviewer's decision. */
export function ReviewQueue() {
  const { orgId, cms, reviewer } = useCms();
  const [offset, setOffset] = useState(0);
  const { data, error } = useAsync(
    () => cms.list({ states: ["in_review"], limit: PAGE_SIZE, offset }),
    [cms, offset],
  );
  return (
    <section>
      <h1>Review queue</h1>
      {!reviewer && <p>Only owners and admins of this organization can approve stories.</p>}
      {error && <p role="alert">{error}</p>}
      {data && (
        <ItemTable
          page={data}
          offset={offset}
          setOffset={setOffset}
          link={(id) => `/orgs/${orgId}/stories/${id}/review`}
          empty="Nothing is waiting for review."
        />
      )}
    </section>
  );
}

/** Read-only rendering of a version's blocks. Unknown block types show their type name. */
export function Blocks({ blocks }: { blocks: Block[] }) {
  return (
    <div className="blocks">
      {blocks.map((b, n) => {
        const text = typeof b.text === "string" ? b.text : "";
        if (b.type === "heading") return <h3 key={n}>{text}</h3>;
        if (b.type === "paragraph") return <p key={n}>{text}</p>;
        return (
          <p key={n} className="block-other">
            [{String(b.type ?? "block")}] {text}
          </p>
        );
      })}
    </div>
  );
}

function Checks({ failed }: { failed: FailedCheck[] }) {
  return (
    <div role="alert">
      <p>Publishing is blocked by:</p>
      <ul>
        {failed.map((f) => (
          <li key={f.check}>
            {f.check}
            {Object.keys(f.details).length > 0 && <>: {JSON.stringify(f.details)}</>}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** One story's current version with the reviewer's actions for its state. */
export function ReviewStory() {
  const { itemId = "" } = useParams();
  const { orgId, cms, reviewer } = useCms();
  const item = useAsync<ItemDetail>(() => cms.get(itemId), [cms, itemId]);
  const versionId = item.data?.current_version_id;
  const version = useAsync<Version | null>(
    () => (versionId ? cms.version(itemId, versionId) : Promise.resolve(null)),
    [cms, itemId, versionId],
  );
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [failed, setFailed] = useState<FailedCheck[]>([]);
  const [kind, setKind] = useState<string>(CORRECTION_KINDS[0]);
  const [note, setNote] = useState("");
  const [publishAt, setPublishAt] = useState("");

  const act = (fn: () => Promise<unknown>) => async () => {
    setBusy(true);
    setErr(null);
    setFailed([]);
    try {
      await fn();
      item.reload();
    } catch (e) {
      const f = failedChecks(e);
      if (f.length) setFailed(f);
      else setErr(message(e));
    } finally {
      setBusy(false);
    }
  };
  const sendBack = async (e: FormEvent) => {
    e.preventDefault();
    await act(async () => {
      await cms.requestChanges(itemId, reason);
      setReason("");
    })();
  };

  const correction = () => (item.data?.published_version_id ? { kind, public_note: note } : undefined);
  const publish = async (e: FormEvent) => {
    e.preventDefault();
    await act(() => cms.publish(itemId, correction()))();
  };

  const schedule = async () => {
    const at = publishAt ? new Date(publishAt) : null;
    if (!at || Number.isNaN(at.getTime())) return setErr("Pick a date and time to publish.");
    if (at.getTime() <= Date.now()) return setErr("Pick a time in the future, or publish now.");
    if (item.data?.published_version_id && !note.trim()) return setErr("Add a note for readers first.");
    await act(async () => {
      await cms.schedule(itemId, at.toISOString(), correction());
      setPublishAt("");
    })();
  };

  if (item.error) return <p role="alert">{item.error}</p>;
  const it = item.data;
  if (!it) return <p>Loading…</p>;
  const v = version.data;
  return (
    <section>
      <p>
        <Link to={`/orgs/${orgId}/review`}>Review queue</Link> · <Link to={`/orgs/${orgId}/stories`}>All stories</Link> ·{" "}
        <Link to={`/orgs/${orgId}/stories/${itemId}`}>Edit</Link>
      </p>
      <h1>{v?.title || it.slug}</h1>
      <p>
        <StateBadge state={it.state} /> · {it.type} · {it.slug}
        {v && <> · version {v.number} by {v.created_by ?? "unknown"} ({v.author_kind})</>}
      </p>
      {err && <p role="alert">{err}</p>}
      {failed.length > 0 && <Checks failed={failed} />}
      {version.error && <p role="alert">{version.error}</p>}
      {v ? (
        <article>
          {v.summary && <p className="summary">{v.summary}</p>}
          <Blocks blocks={v.body as Block[]} />
          {v.change_note && <p><small>Change note: {v.change_note}</small></p>}
        </article>
      ) : (
        !versionId && <p>No content saved yet.</p>
      )}
      {reviewer && it.state === "in_review" && (
        <div className="actions">
          <button disabled={busy} onClick={act(() => cms.approve(itemId))}>
            Approve
          </button>
          <form onSubmit={sendBack}>
            <label>
              What needs changing <textarea value={reason} onChange={(e) => setReason(e.target.value)} required />
            </label>
            <button disabled={busy}>Request changes</button>
          </form>
        </div>
      )}
      {reviewer && it.state === "approved" && (
        <form className="actions" onSubmit={publish}>
          {it.published_version_id && (
            <>
              <p>This story is already published, so readers see a note about what changed.</p>
              <label>
                Kind{" "}
                <select value={kind} onChange={(e) => setKind(e.target.value)}>
                  {CORRECTION_KINDS.map((k) => (
                    <option key={k}>{k}</option>
                  ))}
                </select>
              </label>
              <label>
                Note for readers <textarea value={note} onChange={(e) => setNote(e.target.value)} required />
              </label>
            </>
          )}
          <button disabled={busy}>Publish now</button>
          <label>
            Publish at{" "}
            <input type="datetime-local" value={publishAt} onChange={(e) => setPublishAt(e.target.value)} />
          </label>
          <button type="button" disabled={busy} onClick={schedule}>
            Schedule
          </button>
        </form>
      )}
      {it.state === "scheduled" && it.publish_at && <p>Scheduled to publish {when(it.publish_at)}.</p>}
      {reviewer && it.state === "scheduled" && (
        <div className="actions">
          <button disabled={busy} onClick={act(() => cms.publish(itemId))}>
            Publish now
          </button>
          <button disabled={busy} onClick={act(() => cms.unschedule(itemId))}>
            Cancel schedule
          </button>
        </div>
      )}
      {it.state === "published" && <PublishedActions item={it} onChange={item.reload} />}
      <Variants item={it} onChange={item.reload} />
      <ReaderPolls orgId={orgId} itemId={itemId} />
      <h2>Versions</h2>
      {it.versions.length > 1 && (
        <p>
          <Link to={`/orgs/${orgId}/stories/${itemId}/compare`}>
            {it.published_version_id && it.published_version_id !== it.current_version_id
              ? "See what changed since the published version"
              : "Compare versions"}
          </Link>
        </p>
      )}
      <ol>
        {it.versions.map((x) => (
          <li key={x.id}>
            {x.title || <em>Untitled</em>} ({x.lang}, {x.author_kind})
            {x.id === it.current_version_id && " · current"}
            {x.id === it.published_version_id && " · published"}
          </li>
        ))}
      </ol>
    </section>
  );
}
