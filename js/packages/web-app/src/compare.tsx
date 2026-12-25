import type { ChangeEvent } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import type { Block, ItemDetail, VersionDiff } from "./cms";
import { useI18n } from "./i18n";
import type { I18n } from "./i18n/translate";
import { wordDiff } from "./diff";
import { Blocks, useAsync, useCms } from "./stories";

type Summary = ItemDetail["versions"][number];

const versionLabel = (v: Summary, { t }: I18n) =>
  v.title
    ? t("compare.versionTitled", { number: v.number, title: v.title, lang: v.lang })
    : t("compare.version", { number: v.number, lang: v.lang });
const textOf = (b: Block) => (typeof b.text === "string" ? b.text : "");

/** The versions to compare when the URL names none: the published one (or the one before the
 * current one) against the current one. */
export function defaultPair(item: ItemDetail): [string, string] | null {
  const vs = item.versions;
  if (vs.length < 2) return null;
  const to = item.current_version_id ?? vs[vs.length - 1].id;
  // Another language's text is a translation, not an earlier draft: keep to one language if we can.
  const lang = vs.find((v) => v.id === to)?.lang;
  const same = vs.filter((v) => v.lang === lang);
  const pool = same.length > 1 ? same : vs;
  const at = pool.findIndex((v) => v.id === to);
  const before = at > 0 ? pool[at - 1].id : pool[0].id;
  const published = pool.find((v) => v.id === item.published_version_id && v.id !== to);
  const from = published?.id ?? before;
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
  const { t } = useI18n();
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
        <del className="removed" aria-label={t("compare.removed")}>
          <Blocks blocks={old} />
        </del>
      )}
      {now.length > 0 && (
        <ins className="added" aria-label={t("compare.added")}>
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
  const i18n = useI18n();
  const { t } = i18n;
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
  if (!it) return <p>{t("common.loading")}</p>;
  const pick = (key: "from" | "to") => (e: ChangeEvent<HTMLSelectElement>) =>
    setParams({ from, to, [key]: e.target.value });
  const d = diff.data;
  return (
    <section>
      <p>
        <Link to={`/orgs/${orgId}/stories/${itemId}/review`}>{t("compare.back")}</Link>
      </p>
      <h1>{t("compare.title")}</h1>
      {it.versions.length < 2 ? (
        <p>{t("compare.onlyOne")}</p>
      ) : (
        <p className="actions">
          <label>
            {t("compare.from")}{" "}
            <select value={from} onChange={pick("from")}>
              {it.versions.map((v) => (
                <option key={v.id} value={v.id}>
                  {versionLabel(v, i18n)}
                  {v.id === it.published_version_id ? ` · ${t("review.published")}` : ""}
                </option>
              ))}
            </select>
          </label>{" "}
          <label>
            {t("compare.to")}{" "}
            <select value={to} onChange={pick("to")}>
              {it.versions.map((v) => (
                <option key={v.id} value={v.id}>
                  {versionLabel(v, i18n)}
                  {v.id === it.current_version_id ? ` · ${t("review.current")}` : ""}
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
            <p>{t("compare.same")}</p>
          ) : (
            d.changes.map((c, n) => <Change key={n} change={c} />)
          )}
        </article>
      )}
    </section>
  );
}
