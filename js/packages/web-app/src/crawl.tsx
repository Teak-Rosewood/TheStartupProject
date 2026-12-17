import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { ApiError, unwrap, type ApiClient, type Schemas } from "@tsp/api-client";
import { useSession } from "./session";

export type Source = Schemas["SourceOut"];
export type CrawlPage = Schemas["PageOut"];
export type Collection = Schemas["CollectionOut"];
export type Render = "never" | "auto" | "always";

/** Owners and admins add, pause, recrawl and delete sources; every member can look. The API checks this again. */
export const canManageCrawl = (role: string) => role === "owner" || role === "admin";

export const PAGE_STATUSES: Record<string, string> = {
  queued: "Waiting",
  ok: "Indexed",
  not_modified: "Unchanged",
  skipped_robots: "Blocked by robots.txt",
  error: "Failed",
  gone: "Removed from the site",
};

const SOURCE_STATUSES: Record<string, string> = {
  active: "Active",
  paused: "Paused",
  error: "Stopped by an error",
  deleting: "Being deleted",
};

/** One glob pattern per line or comma; blanks dropped. */
export const patterns = (text: string) =>
  text
    .split(/[\n,]/)
    .map((p) => p.trim())
    .filter(Boolean);

/**
 * What to tell someone when the crawl routes can't be used: the sample API mounts them only when
 * vector search is configured (404), and the `kill:crawl` flag turns them off (503).
 */
export function unavailable(e: unknown): string | null {
  if (!(e instanceof ApiError)) return null;
  if (e.status === 404 && e.type !== "not_found") return "Website crawling isn't set up on this server.";
  if (e.status === 503) return "Website crawling is switched off for now. Your sources are kept.";
  return null;
}

export const PAGE_SIZE = 100;

export function crawlApi(client: ApiClient, orgId: string) {
  const org = { params: { path: { org_id: orgId } } };
  const src = (source_id: string) => ({ params: { path: { org_id: orgId, source_id } } });
  return {
    sources: () => unwrap(client.GET("/api/orgs/{org_id}/crawl/sources", org)),
    add: (body: Schemas["SourceIn"]) => unwrap(client.POST("/api/orgs/{org_id}/crawl/sources", { ...org, body })),
    setStatus: (id: string, status: "active" | "paused") =>
      unwrap(client.PATCH("/api/orgs/{org_id}/crawl/sources/{source_id}", { ...src(id), body: { status } })),
    recrawl: (id: string) => unwrap(client.POST("/api/orgs/{org_id}/crawl/sources/{source_id}/recrawl", src(id))),
    remove: (id: string) => unwrap(client.DELETE("/api/orgs/{org_id}/crawl/sources/{source_id}", src(id))),
    pages: (id: string, status: string, offset: number) =>
      unwrap(
        client.GET("/api/orgs/{org_id}/crawl/sources/{source_id}/pages", {
          params: {
            path: { org_id: orgId, source_id: id },
            query: { ...(status ? { status } : {}), limit: PAGE_SIZE, offset },
          },
        }),
      ),
    collections: () => unwrap(client.GET("/api/orgs/{org_id}/vector/collections", org)),
    createCollection: (name: string) =>
      unwrap(client.POST("/api/orgs/{org_id}/vector/collections", { ...org, body: { name } })),
  };
}

type Api = ReturnType<typeof crawlApi>;

const when = (at: string | null | undefined) => (at ? new Date(at).toLocaleString() : "never");

/** An organization's crawled websites: the sources, their pages, and (for admins) adding and changing them. */
export function Crawl() {
  const { orgId = "" } = useParams();
  const { me, client } = useSession();
  const org = me.organizations.find((o) => o.id === orgId);
  const [sources, setSources] = useState<Source[] | null>(null);
  const [collections, setCollections] = useState<Collection[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const [off, setOff] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const api = crawlApi(client, orgId);

  const load = useCallback(() => {
    api.sources().then(
      (s) => {
        setSources(s);
        setOff(null);
      },
      (e) => (unavailable(e) ? setOff(unavailable(e)) : setErr((e as Error).message)),
    );
    api.collections().then(setCollections, () => setCollections([]));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [client, orgId]);
  useEffect(load, [load]);

  if (!org) return <p>Organization not found.</p>;
  const manage = canManageCrawl(org.role);
  const names = new Map(collections.map((c) => [c.id, c.name]));

  const act = async (fn: () => Promise<unknown>, done?: string) => {
    setErr(null);
    setNotice(null);
    try {
      await fn();
      if (done) setNotice(done);
      load();
    } catch (x) {
      setErr((x as Error).message);
    }
  };

  const remove = (s: Source) => {
    if (!window.confirm(`Delete ${s.seed_url}? Its pages are taken out of search, and this can't be undone.`)) return;
    if (open === s.id) setOpen(null);
    void act(() => api.remove(s.id), `Deleting ${s.seed_url}. Its pages leave search over the next few minutes.`);
  };

  return (
    <section>
      <h1>Website crawling</h1>
      <p>
        <Link to={`/orgs/${orgId}`}>Back to {org.name}</Link>
      </p>
      <p>
        Pages from these websites are kept up to date in {org.name}'s search collections. The crawler stays on each
        site's own host and follows its robots.txt.
      </p>
      {off && <p role="note">{off}</p>}
      {err && <p role="alert">{err}</p>}
      {notice && <p role="status">{notice}</p>}
      {!off && sources?.length === 0 && <p>No websites yet.</p>}
      <ul>
        {sources?.map((s) => (
          <li key={s.id}>
            <strong>{s.seed_url}</strong> · {SOURCE_STATUSES[s.status] ?? s.status} · into{" "}
            {names.get(s.collection_id) ?? "a collection"} · last crawled {when(s.last_run_at)} · every {s.refresh_hours}{" "}
            hours{" "}
            {s.status !== "deleting" && (
              <button onClick={() => setOpen(open === s.id ? null : s.id)} aria-expanded={open === s.id}>
                {open === s.id ? "Hide pages" : "Pages"}
              </button>
            )}
            {manage && s.status !== "deleting" && (
              <>
                {" "}
                {s.status === "paused" ? (
                  <button onClick={() => act(() => api.setStatus(s.id, "active"))}>Resume</button>
                ) : (
                  <button onClick={() => act(() => api.setStatus(s.id, "paused"))}>Pause</button>
                )}{" "}
                <button
                  onClick={() => act(() => api.recrawl(s.id), `Crawling ${s.seed_url} again. Pages update as they're fetched.`)}
                  disabled={s.status === "paused"}
                >
                  Crawl now
                </button>{" "}
                <button onClick={() => remove(s)}>Delete</button>
              </>
            )}
            {open === s.id && <Pages api={api} source={s} />}
          </li>
        ))}
      </ul>
      {manage && !off && <AddSource api={api} collections={collections} onAdded={load} />}
    </section>
  );
}

/** A source's pages, filtered by status, a hundred at a time. */
function Pages({ api, source }: { api: Api; source: Source }) {
  const [status, setStatus] = useState("");
  const [rows, setRows] = useState<CrawlPage[] | null>(null);
  const [more, setMore] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const fetchFrom = useCallback(
    (offset: number) =>
      api.pages(source.id, status, offset).then(
        (got) => {
          setRows((prev) => (offset === 0 ? got : [...(prev ?? []), ...got]));
          setMore(got.length === PAGE_SIZE);
        },
        (e) => setErr((e as Error).message),
      ),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [source.id, status],
  );
  useEffect(() => {
    setRows(null);
    setErr(null);
    void fetchFrom(0);
  }, [fetchFrom]);

  return (
    <div>
      <label>
        Show{" "}
        <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label={`Pages of ${source.seed_url}`}>
          <option value="">All pages</option>
          {Object.entries(PAGE_STATUSES).map(([v, label]) => (
            <option key={v} value={v}>
              {label}
            </option>
          ))}
        </select>
      </label>
      {err && <p role="alert">{err}</p>}
      {rows?.length === 0 && <p>No pages {status ? "with this status" : "yet"}.</p>}
      <ul>
        {rows?.map((p) => (
          <li key={p.id}>
            {p.final_url && p.final_url !== p.url ? `${p.url} → ${p.final_url}` : p.url} ·{" "}
            {PAGE_STATUSES[p.status] ?? p.status}
            {p.http_status ? ` (HTTP ${p.http_status})` : ""}
            {p.error ? ` · ${p.error}` : ""} · fetched {when(p.fetched_at)}
          </li>
        ))}
      </ul>
      {more && <button onClick={() => fetchFrom(rows?.length ?? 0)}>Show more pages</button>}
    </div>
  );
}

const NEW = "__new__";

/** The form for a new source. A collection that doesn't exist yet is made first. */
function AddSource({ api, collections, onAdded }: { api: Api; collections: Collection[]; onAdded: () => void }) {
  const [seed, setSeed] = useState("");
  const [sitemap, setSitemap] = useState("");
  const [picked, setPicked] = useState("");
  const [newName, setNewName] = useState("");
  const [include, setInclude] = useState("");
  const [exclude, setExclude] = useState("");
  const [depth, setDepth] = useState(2);
  const [maxPages, setMaxPages] = useState(500);
  const [render, setRender] = useState<Render>("never");
  const [refresh, setRefresh] = useState(168);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const choice = picked || (collections[0]?.name ?? NEW);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setErr(null);
    const collection = choice === NEW ? newName.trim() : choice;
    if (!collection) {
      setErr("Name the new collection.");
      return;
    }
    setBusy(true);
    try {
      if (choice === NEW && !collections.some((c) => c.name === collection)) await api.createCollection(collection);
      await api.add({
        collection,
        seed_url: seed.trim(),
        sitemap_url: sitemap.trim() || null,
        include: patterns(include),
        exclude: patterns(exclude),
        max_depth: depth,
        max_pages: maxPages,
        render,
        refresh_hours: refresh,
      });
      setSeed("");
      setSitemap("");
      setInclude("");
      setExclude("");
      setNewName("");
      setPicked("");
      onAdded();
    } catch (x) {
      setErr((x as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit}>
      <h2>Add a website</h2>
      <p>
        <label>
          Website address{" "}
          <input type="url" value={seed} onChange={(e) => setSeed(e.target.value)} required maxLength={2000} size={40} />
        </label>
      </p>
      <p>
        <label>
          Sitemap address (optional){" "}
          <input type="url" value={sitemap} onChange={(e) => setSitemap(e.target.value)} maxLength={2000} size={40} />
        </label>
      </p>
      <p>
        <label>
          Collection{" "}
          <select value={choice} onChange={(e) => setPicked(e.target.value)}>
            {collections.map((c) => (
              <option key={c.id} value={c.name}>
                {c.name}
              </option>
            ))}
            <option value={NEW}>New collection…</option>
          </select>
        </label>{" "}
        {choice === NEW && (
          <label>
            New collection name{" "}
            <input value={newName} onChange={(e) => setNewName(e.target.value)} maxLength={80} />
          </label>
        )}
      </p>
      <p>
        <label>
          Only pages matching (one pattern per line, optional){" "}
          <textarea value={include} onChange={(e) => setInclude(e.target.value)} rows={2} placeholder="/docs/*" />
        </label>
      </p>
      <p>
        <label>
          Skip pages matching (optional){" "}
          <textarea value={exclude} onChange={(e) => setExclude(e.target.value)} rows={2} placeholder="/blog/tag/*" />
        </label>
      </p>
      <p>
        <label>
          Links to follow from the first page{" "}
          <input type="number" min={0} max={10} value={depth} onChange={(e) => setDepth(Number(e.target.value))} />
        </label>{" "}
        <label>
          Most pages{" "}
          <input type="number" min={1} max={10000} value={maxPages} onChange={(e) => setMaxPages(Number(e.target.value))} />
        </label>{" "}
        <label>
          Crawl again every (hours){" "}
          <input type="number" min={1} value={refresh} onChange={(e) => setRefresh(Number(e.target.value))} />
        </label>
      </p>
      <p>
        <label>
          Run page scripts{" "}
          <select value={render} onChange={(e) => setRender(e.target.value as Render)}>
            <option value="never">Never</option>
            <option value="auto">When a page needs it</option>
            <option value="always">Always</option>
          </select>
        </label>
      </p>
      {err && <p role="alert">{err}</p>}
      <button disabled={busy}>Add website</button>
    </form>
  );
}
