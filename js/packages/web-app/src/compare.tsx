import type { ChangeEvent } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import type { Block, ItemDetail, VersionDiff } from "./cms";
import { wordDiff } from "./diff";
import { Blocks, useAsync, useCms } from "./stories";

type Summary = ItemDetail["versions"][number];

const label = (v: Summary) => `Version ${v.number}${v.title ? `: ${v.title}` : ""} (${v.lang})`;
const textOf = (b: Block) => (typeof b.text === "string" ? b.text : "");

/** The versions to compare when the URL names none: the published one (or the one before the
 * current one) against the current one. */
export function defaultPair(item: ItemDetail): [string, string] | null {
  const vs = item.versions;
  if (vs.length < 2) return null;
  const to = item.current_version_id ?? vs[vs.length - 1].id;
  const at = vs.findIndex((v) => v.id === to);
  const before = at > 0 ? vs[at - 1].id : vs[0].id;
  const from = item.published_version_id && item.published_version_id !== to ? item.published_version_id : before;
  return from === to ? null : [from, to];
}

/** Old and new text with the changed words marked. */
function Words({ before, after }: { before: string; after: string }) {
  return (
    <>
      {wordDiff(before, after).map((p, n) =>
        p.op === "same" ? <span key={n}>{p.text}</span> : p.op === "del" ? <del key={n}>{p.text}</del> : <ins key={n}>{p.text}</ins>,
      )}
    </>
  );
}

function Change({ change }: { change: VersionDiff["changes"][number] }) {
  const [old, now] = [change.old as Block[], change.new as Block[]];
  // One block changed into one block of the same kind: show it word by word.
  if (change.op === "replace" && old.length === 1 && now.length === 1 && old[0].type === now[0].type) {
    const Tag = old[0].type === "heading" ? "h3" : "p";
    return (
      <div className="change">
        <Tag>
          <Words before={textOf(old[0])} after={textOf(now[0])} />
        </Tag>
      </div>
    );
  }
  return (
    <div className="change">
      {old.length > 0 && (
        <del className="removed" aria-label="Removed">
          <Blocks blocks={old} />
        </del>
      )}
      {now.length > 0 && (
        <ins className="added" aria-label="Added">
          <Blocks blocks={now} />
        </ins>
      )}
    </div>
  );
}

/** Two versions of a story side by side in time: title, summary and the blocks that changed. */
export function CompareVersions() {
  const { itemId = "" } = useParams();
  const { orgId, cms } = useCms();
  const [params, setParams] = useSearchParams();
  const item = useAsync<ItemDetail>(() => cms.get(itemId), [cms, itemId]);
  const pair = item.data ? defaultPair(item.data) : null;
  const from = params.get("from") ?? pair?.[0] ?? "";
  const to = params.get("to") ?? pair?.[1] ?? "";
  const diff = useAsync<VersionDiff | null>(
    () => (from && to ? cms.diff(itemId, from, to) : Promise.resolve(null)),
    [cms, itemId, from, to],
  );

  if (item.error) return <p role="alert">{item.error}</p>;
  const it = item.data;
  if (!it) return <p>Loading…</p>;
  const pick = (key: "from" | "to") => (e: ChangeEvent<HTMLSelectElement>) =>
    setParams({ from, to, [key]: e.target.value });
  const d = diff.data;
  return (
    <section>
      <p>
        <Link to={`/orgs/${orgId}/stories/${itemId}/review`}>Back to the story</Link>
      </p>
      <h1>Compare versions</h1>
      {it.versions.length < 2 ? (
        <p>This story has only one version so far.</p>
      ) : (
        <p className="actions">
          <label>
            From{" "}
            <select value={from} onChange={pick("from")}>
              {it.versions.map((v) => (
                <option key={v.id} value={v.id}>
                  {label(v)}
                  {v.id === it.published_version_id ? " · published" : ""}
                </option>
              ))}
            </select>
          </label>{" "}
          <label>
            To{" "}
            <select value={to} onChange={pick("to")}>
              {it.versions.map((v) => (
                <option key={v.id} value={v.id}>
                  {label(v)}
                  {v.id === it.current_version_id ? " · current" : ""}
                </option>
              ))}
            </select>
          </label>
        </p>
      )}
      {diff.error && <p role="alert">{diff.error}</p>}
      {d && (
        <article className="diff">
          {d.title && (
            <h2>
              <Words before={d.title.old} after={d.title.new} />
            </h2>
          )}
          {d.summary && (
            <p className="summary">
              <Words before={d.summary.old} after={d.summary.new} />
            </p>
          )}
          {!d.title && !d.summary && d.changes.length === 0 ? (
            <p>These versions have the same title, summary and text.</p>
          ) : (
            d.changes.map((c, n) => <Change key={n} change={c} />)
          )}
        </article>
      )}
    </section>
  );
}
