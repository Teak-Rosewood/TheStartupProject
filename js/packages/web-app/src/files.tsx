import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { ApiError, unwrap, type ApiClient, type Schemas } from "@tsp/api-client";
import { useSession } from "./session";

export type StoredFile = Schemas["FileOut"];
export type FileList = Schemas["FileList"];

/** Owners and admins delete files; every member can upload and download. The API checks this again. */
export const canDeleteFiles = (role: string) => role === "owner" || role === "admin";

/** A byte count the way people read it: 512 bytes, 3.4 KB, 12 MB. */
export function formatBytes(n: number): string {
  if (n < 1024) return `${n} ${n === 1 ? "byte" : "bytes"}`;
  const units = ["KB", "MB", "GB", "TB"];
  let v = n / 1024;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i += 1;
  }
  return `${v >= 10 ? Math.round(v) : Math.round(v * 10) / 10} ${units[i]}`;
}

/** Why a file can't be uploaded before asking the API, or null when it can. */
export function checkFile(file: { size: number; type: string }, list: FileList): string | null {
  if (!list.allowed_types.includes(file.type)) return "That type of file isn't accepted here.";
  if (file.size === 0) return "That file is empty.";
  if (file.size > list.max_bytes) return `Files can be up to ${formatBytes(list.max_bytes)}.`;
  if (list.used_bytes + file.size > list.quota_bytes)
    return "There isn't enough storage left for that file. Delete some files first.";
  return null;
}

/** The file isn't checked yet (the content scanner couldn't be reached); its upload is kept for another try. */
export const scanPending = (e: unknown) => e instanceof ApiError && e.status === 503;

export function filesApi(client: ApiClient, orgId: string, post: typeof fetch = (...a) => fetch(...a)) {
  const org = { params: { path: { org_id: orgId } } };
  const file = (file_id: string) => ({ params: { path: { org_id: orgId, file_id } } });
  const complete = (id: string) => unwrap(client.POST("/api/orgs/{org_id}/files/{file_id}/complete", file(id)));
  return {
    list: () => unwrap(client.GET("/api/orgs/{org_id}/files", org)),
    complete,
    /** Ask for a signed upload and send the bytes straight to storage; `complete` then has the API check them. */
    upload: async (f: File) => {
      const ticket = await unwrap(
        client.POST("/api/orgs/{org_id}/files", {
          ...org,
          body: { filename: f.name, content_type: f.type, size: f.size },
        }),
      );
      const form = new FormData();
      for (const [k, v] of Object.entries(ticket.upload.fields)) form.append(k, v);
      form.append("file", f);
      const sent = await post(ticket.upload.url, { method: "POST", body: form });
      if (!sent.ok) throw new Error("The upload didn't go through. Try again.");
      return ticket.file_id;
    },
    download: (id: string) => unwrap(client.GET("/api/orgs/{org_id}/files/{file_id}/download", file(id))),
    remove: (id: string) => unwrap(client.DELETE("/api/orgs/{org_id}/files/{file_id}", file(id))),
  };
}

/** An organization's uploaded files: storage used, upload, download and (for admins) delete. */
export function Files({ open = (url: string) => window.location.assign(url) }: { open?: (url: string) => void }) {
  const { orgId = "" } = useParams();
  const { me, client } = useSession();
  const org = me.organizations.find((o) => o.id === orgId);
  const [list, setList] = useState<FileList | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [chosen, setChosen] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [waiting, setWaiting] = useState<{ id: string; name: string } | null>(null);
  const api = filesApi(client, orgId);

  const load = useCallback(() => {
    api.list().then(setList, (e) => setErr((e as Error).message));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [client, orgId]);
  useEffect(load, [load]);

  if (!org) return <p>Organization not found.</p>;

  const run = async (fn: () => Promise<string | void>) => {
    setErr(null);
    setNotice(null);
    setBusy(true);
    try {
      const done = await fn();
      if (done) setNotice(done);
    } catch (x) {
      setErr((x as Error).message);
    } finally {
      setBusy(false);
      load();
    }
  };

  const finish = async (id: string, name: string) => {
    try {
      await api.complete(id);
      setWaiting(null);
      return `${name} is uploaded.`;
    } catch (e) {
      if (!scanPending(e)) throw e;
      setWaiting({ id, name });
      return `${name} arrived, but it couldn't be checked yet. Check it again in a minute.`;
    }
  };

  const upload = (e: FormEvent) => {
    e.preventDefault();
    if (!chosen || !list) return;
    const problem = checkFile(chosen, list);
    if (problem) {
      setNotice(null);
      setErr(problem);
      return;
    }
    const f = chosen;
    void run(async () => {
      const id = await api.upload(f);
      setChosen(null);
      (e.target as HTMLFormElement).reset();
      return finish(id, f.name);
    });
  };

  const download = (f: StoredFile) =>
    void run(async () => {
      open((await api.download(f.id)).url);
    });

  const remove = (f: StoredFile) => {
    if (!window.confirm(`Delete ${f.filename}? This can't be undone.`)) return;
    void run(async () => {
      await api.remove(f.id);
      return `${f.filename} is deleted.`;
    });
  };

  return (
    <section>
      <h1>Files</h1>
      <p>
        <Link to={`/orgs/${orgId}`}>Back to {org.name}</Link>
      </p>
      {err && <p role="alert">{err}</p>}
      {notice && <p role="status">{notice}</p>}
      {list && (
        <p>
          {formatBytes(list.used_bytes)} of {formatBytes(list.quota_bytes)} used.
        </p>
      )}
      {waiting && (
        <button disabled={busy} onClick={() => void run(() => finish(waiting.id, waiting.name))}>
          Check {waiting.name} again
        </button>
      )}
      {list && (
        <form onSubmit={upload}>
          <label>
            File to upload
            <input
              type="file"
              accept={list.allowed_types.join(",")}
              onChange={(e) => setChosen(e.target.files?.[0] ?? null)}
            />
          </label>
          <button type="submit" disabled={!chosen || busy}>
            Upload
          </button>
          <p>Up to {formatBytes(list.max_bytes)} each.</p>
        </form>
      )}
      {list?.files.length === 0 && <p>No files yet.</p>}
      {list && list.files.length > 0 && (
        <ul>
          {list.files.map((f) => (
            <li key={f.id}>
              {f.filename} ({formatBytes(f.size)}, {new Date(f.created_at).toLocaleDateString()}){" "}
              <button disabled={busy} onClick={() => download(f)}>
                Download
              </button>
              {canDeleteFiles(org.role) && (
                <button disabled={busy} onClick={() => remove(f)}>
                  Delete
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
