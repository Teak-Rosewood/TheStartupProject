import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { ApiError, unwrap, type ApiClient, type Schemas } from "@tsp/api-client";
import { useSession } from "./session";
import { rich, useI18n } from "./i18n";
import { english, type I18n } from "./i18n/translate";

export type Collection = Schemas["CollectionOut"];
export type SearchDocument = Schemas["DocumentOut"];
export type Hit = Schemas["SearchHit"];

/** Owners and admins make collections and delete documents; every member adds documents and searches. */
export const canManageSearch = (role: string) => role === "owner" || role === "admin";

/** The API lists the newest 500 documents of a collection. */
export const DOCUMENT_LIMIT = 500;

/**
 * What to say when search can't be used: the sample API mounts the vector routes only when an AI
 * provider is configured (404), and the `kill:vector` flag turns them off (503).
 */
export function searchUnavailable(e: unknown, { t }: I18n = english): string | null {
  if (!(e instanceof ApiError)) return null;
  if (e.status === 404 && e.type === "http_error") return t("search.notSetUp");
  if (e.status === 503) return t("search.switchedOff");
  return null;
}

/** The first `n` characters of a passage, cut at a word. */
export function snippet(text: string, n = 280) {
  const t = text.replace(/\s+/g, " ").trim();
  if (t.length <= n) return t;
  const cut = t.slice(0, n);
  const space = cut.lastIndexOf(" ");
  return `${space > n / 2 ? cut.slice(0, space) : cut}…`;
}

export function searchApi(client: ApiClient, orgId: string) {
  const org = { params: { path: { org_id: orgId } } };
  return {
    collections: () => unwrap(client.GET("/api/orgs/{org_id}/vector/collections", org)),
    createCollection: (name: string) =>
      unwrap(client.POST("/api/orgs/{org_id}/vector/collections", { ...org, body: { name } })),
    documents: (collection: string) =>
      unwrap(
        client.GET("/api/orgs/{org_id}/vector/documents", {
          params: { path: { org_id: orgId }, query: { collection } },
        }),
      ),
    addText: (collection: string, title: string, text: string) =>
      unwrap(client.POST("/api/orgs/{org_id}/vector/documents", { ...org, body: { collection, title, text } })),
    remove: (id: string) =>
      unwrap(
        client.DELETE("/api/orgs/{org_id}/vector/documents/{document_id}", {
          params: { path: { org_id: orgId, document_id: id } },
        }),
      ),
    search: (collection: string, query: string, k = 10) =>
      unwrap(client.POST("/api/orgs/{org_id}/vector/search", { ...org, body: { collection, query, k } })),
  };
}

type Api = ReturnType<typeof searchApi>;

/** An organization's search collections: their documents, adding text, and a box to try a search. */
export function Search() {
  const { orgId = "" } = useParams();
  const { me, client } = useSession();
  const i18n = useI18n();
  const { t } = i18n;
  const org = me.organizations.find((o) => o.id === orgId);
  const [collections, setCollections] = useState<Collection[] | null>(null);
  const [picked, setPicked] = useState("");
  const [off, setOff] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [newName, setNewName] = useState("");
  const api = searchApi(client, orgId);

  const load = useCallback(
    (select?: string) =>
      api.collections().then(
        (cs) => {
          setCollections(cs);
          setOff(null);
          if (select) setPicked(select);
        },
        (e) => (searchUnavailable(e, i18n) ? setOff(searchUnavailable(e, i18n)) : setErr((e as Error).message)),
      ),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [client, orgId, i18n],
  );
  useEffect(() => {
    void load();
  }, [load]);

  if (!org) return <p>{t("common.orgNotFound")}</p>;
  const manage = canManageSearch(org.role);
  const current = picked || collections?.[0]?.name || "";

  const create = async (e: FormEvent) => {
    e.preventDefault();
    setErr(null);
    try {
      const c = await api.createCollection(newName.trim());
      setNewName("");
      await load(c.name);
    } catch (x) {
      setErr((x as Error).message);
    }
  };

  return (
    <section>
      <h1>{t("search.title")}</h1>
      <p>
        <Link to={`/orgs/${orgId}`}>{t("common.backTo", { name: org.name })}</Link>
      </p>
      <p>
        {rich(t("search.intro", { org: org.name }), {
          link: <Link to={`/orgs/${orgId}/crawl`}>{t("search.crawlLink")}</Link>,
        })}
      </p>
      {off && <p role="note">{off}</p>}
      {err && <p role="alert">{err}</p>}
      {!off && collections?.length === 0 && <p>{t("search.none")}</p>}
      {collections && collections.length > 0 && (
        <p>
          <label>
            {t("search.collection")}{" "}
            <select value={current} onChange={(e) => setPicked(e.target.value)}>
              {collections.map((c) => (
                <option key={c.id} value={c.name}>
                  {c.name}
                </option>
              ))}
            </select>
          </label>
        </p>
      )}
      {current && !off && <CollectionView key={current} api={api} collection={current} manage={manage} />}
      {manage && !off && collections && (
        <form onSubmit={create}>
          <h2>{t("search.newCollection")}</h2>
          <label>
            {t("search.name")} <input value={newName} onChange={(e) => setNewName(e.target.value)} required maxLength={80} />
          </label>{" "}
          <button>{t("search.make")}</button>
        </form>
      )}
    </section>
  );
}

function CollectionView({ api, collection, manage }: { api: Api; collection: string; manage: boolean }) {
  const [docs, setDocs] = useState<SearchDocument[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const { t, label, dateTime } = useI18n();

  const load = useCallback(
    () => api.documents(collection).then(setDocs, (e) => setErr((e as Error).message)),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [collection],
  );
  useEffect(() => {
    void load();
  }, [load]);

  const remove = async (d: SearchDocument) => {
    if (!window.confirm(t("search.deleteConfirm", { title: d.title || t("common.untitled") }))) return;
    setErr(null);
    setNotice(null);
    try {
      await api.remove(d.id);
      void load();
    } catch (x) {
      setErr((x as Error).message);
    }
  };

  return (
    <>
      <TrySearch api={api} collection={collection} />
      <h2>{t("search.documents")}</h2>
      {err && <p role="alert">{err}</p>}
      {notice && <p role="status">{notice}</p>}
      {docs?.length === 0 && <p>{t("search.noDocuments", { collection })}</p>}
      {docs && docs.length >= DOCUMENT_LIMIT && <p>{t("search.limit", { limit: DOCUMENT_LIMIT })}</p>}
      <ul>
        {docs?.map((d) => (
          <li key={d.id}>
            {d.title || t("common.untitled")} · {label("docStatus", d.status)}
            {d.error ? ` · ${d.error}` : ""} · {t("search.added", { when: dateTime(d.created_at) })}
            {manage && d.status !== "deleting" && (
              <>
                {" "}
                <button onClick={() => remove(d)}>{t("common.delete")}</button>
              </>
            )}
          </li>
        ))}
      </ul>
      <AddText
        api={api}
        collection={collection}
        onAdded={(title) => {
          setNotice(t("search.addedNotice", { title: title || t("common.untitled") }));
          void load();
        }}
      />
    </>
  );
}

function TrySearch({ api, collection }: { api: Api; collection: string }) {
  const i18n = useI18n();
  const { t } = i18n;
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<Hit[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const run = async (e: FormEvent) => {
    e.preventDefault();
    setErr(null);
    setBusy(true);
    try {
      setHits((await api.search(collection, query.trim())).results);
    } catch (x) {
      setHits(null);
      setErr(searchUnavailable(x, i18n) ?? (x as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={run}>
      <h2>{t("search.try")}</h2>
      <label>
        {t("search.in", { collection })}{" "}
        <input type="search" value={query} onChange={(e) => setQuery(e.target.value)} required maxLength={2000} size={40} />
      </label>{" "}
      <button disabled={busy}>{t("search.button")}</button>
      {err && <p role="alert">{err}</p>}
      {hits?.length === 0 && <p>{t("search.noMatch", { collection })}</p>}
      {hits && hits.length > 0 && (
        <ol aria-label={t("search.results")}>
          {hits.map((h) => (
            <li key={h.chunk_id}>
              <strong>{h.title || t("common.untitled")}</strong> <small>{t("search.score", { score: h.score.toFixed(2) })}</small>
              {h.source ? <small> · {h.source}</small> : null}
              <p>{snippet(h.content)}</p>
            </li>
          ))}
        </ol>
      )}
    </form>
  );
}

function AddText({ api, collection, onAdded }: { api: Api; collection: string; onAdded: (title: string) => void }) {
  const i18n = useI18n();
  const { t } = i18n;
  const [title, setTitle] = useState("");
  const [text, setText] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setErr(null);
    setBusy(true);
    try {
      const d = await api.addText(collection, title.trim(), text);
      setTitle("");
      setText("");
      onAdded(d.title);
    } catch (x) {
      setErr(searchUnavailable(x, i18n) ?? (x as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit}>
      <h2>{t("search.addText")}</h2>
      <p>
        <label>
          {t("search.docTitle")} <input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={300} size={40} />
        </label>
      </p>
      <p>
        <label>
          {t("search.text")} <textarea value={text} onChange={(e) => setText(e.target.value)} required rows={6} cols={60} />
        </label>
      </p>
      {err && <p role="alert">{err}</p>}
      <button disabled={busy}>{t("search.addTo", { collection })}</button>
    </form>
  );
}
