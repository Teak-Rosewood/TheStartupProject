import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { ApiError, unwrap, type ApiClient, type Schemas } from "@tsp/api-client";
import { useSession } from "./session";

export type Collection = Schemas["CollectionOut"];
export type SearchDocument = Schemas["DocumentOut"];
export type Hit = Schemas["SearchHit"];

/** Owners and admins make collections and delete documents; every member adds documents and searches. */
export const canManageSearch = (role: string) => role === "owner" || role === "admin";

export const DOCUMENT_STATUSES: Record<string, string> = {
  pending: "Being indexed",
  ready: "Searchable",
  failed: "Failed",
  deleting: "Being deleted",
};

/** The API lists the newest 500 documents of a collection. */
export const DOCUMENT_LIMIT = 500;

/**
 * What to say when search can't be used: the sample API mounts the vector routes only when an AI
 * provider is configured (404), and the `kill:vector` flag turns them off (503).
 */
export function searchUnavailable(e: unknown): string | null {
  if (!(e instanceof ApiError)) return null;
  if (e.status === 404 && e.type === "http_error") return "Search isn't set up on this server.";
  if (e.status === 503) return "Search is switched off for now. Your documents are kept.";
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
        (e) => (searchUnavailable(e) ? setOff(searchUnavailable(e)) : setErr((e as Error).message)),
      ),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [client, orgId],
  );
  useEffect(() => {
    void load();
  }, [load]);

  if (!org) return <p>Organization not found.</p>;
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
      <h1>Search collections</h1>
      <p>
        <Link to={`/orgs/${orgId}`}>Back to {org.name}</Link>
      </p>
      <p>
        Documents in a collection are split into passages and indexed, so {org.name}'s apps and AI features can find
        them by meaning. Websites can be added on the <Link to={`/orgs/${orgId}/crawl`}>website crawling</Link> page.
      </p>
      {off && <p role="note">{off}</p>}
      {err && <p role="alert">{err}</p>}
      {!off && collections?.length === 0 && <p>No collections yet.</p>}
      {collections && collections.length > 0 && (
        <p>
          <label>
            Collection{" "}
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
          <h2>New collection</h2>
          <label>
            Name <input value={newName} onChange={(e) => setNewName(e.target.value)} required maxLength={80} />
          </label>{" "}
          <button>Make collection</button>
        </form>
      )}
    </section>
  );
}

function CollectionView({ api, collection, manage }: { api: Api; collection: string; manage: boolean }) {
  const [docs, setDocs] = useState<SearchDocument[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(
    () => api.documents(collection).then(setDocs, (e) => setErr((e as Error).message)),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [collection],
  );
  useEffect(() => {
    void load();
  }, [load]);

  const remove = async (d: SearchDocument) => {
    if (!window.confirm(`Delete "${d.title || "Untitled"}"? It stops showing in search, and this can't be undone.`))
      return;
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
      <h2>Documents</h2>
      {err && <p role="alert">{err}</p>}
      {notice && <p role="status">{notice}</p>}
      {docs?.length === 0 && <p>No documents in {collection} yet.</p>}
      {docs && docs.length >= DOCUMENT_LIMIT && <p>Showing the newest {DOCUMENT_LIMIT} documents.</p>}
      <ul>
        {docs?.map((d) => (
          <li key={d.id}>
            {d.title || "Untitled"} · {DOCUMENT_STATUSES[d.status] ?? d.status}
            {d.error ? ` · ${d.error}` : ""} · added {new Date(d.created_at).toLocaleString()}
            {manage && d.status !== "deleting" && (
              <>
                {" "}
                <button onClick={() => remove(d)}>Delete</button>
              </>
            )}
          </li>
        ))}
      </ul>
      <AddText
        api={api}
        collection={collection}
        onAdded={(title) => {
          setNotice(`Added "${title || "Untitled"}". It's searchable once indexing finishes.`);
          void load();
        }}
      />
    </>
  );
}

function TrySearch({ api, collection }: { api: Api; collection: string }) {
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
      setErr(searchUnavailable(x) ?? (x as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={run}>
      <h2>Try a search</h2>
      <label>
        Search {collection}{" "}
        <input type="search" value={query} onChange={(e) => setQuery(e.target.value)} required maxLength={2000} size={40} />
      </label>{" "}
      <button disabled={busy}>Search</button>
      {err && <p role="alert">{err}</p>}
      {hits?.length === 0 && <p>Nothing in {collection} matches that.</p>}
      {hits && hits.length > 0 && (
        <ol aria-label="Search results">
          {hits.map((h) => (
            <li key={h.chunk_id}>
              <strong>{h.title || "Untitled"}</strong> <small>(match {h.score.toFixed(2)})</small>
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
      setErr(searchUnavailable(x) ?? (x as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit}>
      <h2>Add text</h2>
      <p>
        <label>
          Title <input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={300} size={40} />
        </label>
      </p>
      <p>
        <label>
          Text <textarea value={text} onChange={(e) => setText(e.target.value)} required rows={6} cols={60} />
        </label>
      </p>
      {err && <p role="alert">{err}</p>}
      <button disabled={busy}>Add to {collection}</button>
    </form>
  );
}
