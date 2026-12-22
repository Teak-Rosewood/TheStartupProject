import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { ApiError, unwrap, type ApiClient, type Schemas } from "@tsp/api-client";
import { useSession } from "./session";
import { useI18n } from "./i18n";
import { english, type I18n } from "./i18n/translate";

export type StoredFile = Schemas["FileOut"];
export type FileList = Schemas["FileList"];

/** Owners and admins delete files; every member can upload and download. The API checks this again. */
export const canDeleteFiles = (role: string) => role === "owner" || role === "admin";

/** A byte count the way people read it: 512 bytes, 3.4 KB, 12 MB. */
export function formatBytes(n: number, { t }: I18n = english): string {
  if (n < 1024) return t("files.bytes", { count: n });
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
export function checkFile(file: { size: number; type: string }, list: FileList, i18n: I18n = english): string | null {
  const { t } = i18n;
  if (!list.allowed_types.includes(file.type)) return t("files.badType");
  if (file.size === 0) return t("files.empty");
  if (file.size > list.max_bytes) return t("files.tooBig", { size: formatBytes(list.max_bytes, i18n) });
  if (list.used_bytes + file.size > list.quota_bytes) return t("files.noRoom");
  return null;
}

/** The file isn't checked yet (the content scanner couldn't be reached); its upload is kept for another try. */
export const scanPending = (e: unknown) => e instanceof ApiError && e.status === 503;

export function filesApi(
  client: ApiClient,
  orgId: string,
  post: typeof fetch = (...a) => fetch(...a),
  { t }: I18n = english,
) {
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
      if (!sent.ok) throw new Error(t("files.uploadFailed"));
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
  const i18n = useI18n();
  const { t, date } = i18n;
  const org = me.organizations.find((o) => o.id === orgId);
  const [list, setList] = useState<FileList | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [chosen, setChosen] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [waiting, setWaiting] = useState<{ id: string; name: string } | null>(null);
  const api = filesApi(client, orgId, undefined, i18n);

  const load = useCallback(() => {
    api.list().then(setList, (e) => setErr((e as Error).message));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [client, orgId]);
  useEffect(load, [load]);

  if (!org) return <p>{t("common.orgNotFound")}</p>;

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
      return t("files.uploaded", { name });
    } catch (e) {
      if (!scanPending(e)) throw e;
      setWaiting({ id, name });
      return t("files.unchecked", { name });
    }
  };

  const upload = (e: FormEvent) => {
    e.preventDefault();
    if (!chosen || !list) return;
    const problem = checkFile(chosen, list, i18n);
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
    if (!window.confirm(t("files.deleteConfirm", { name: f.filename }))) return;
    void run(async () => {
      await api.remove(f.id);
      return t("files.deleted", { name: f.filename });
    });
  };

  return (
    <section>
      <h1>{t("files.title")}</h1>
      <p>
        <Link to={`/orgs/${orgId}`}>{t("common.backTo", { name: org.name })}</Link>
      </p>
      {err && <p role="alert">{err}</p>}
      {notice && <p role="status">{notice}</p>}
      {list && (
        <p>
          {t("files.used", { used: formatBytes(list.used_bytes, i18n), quota: formatBytes(list.quota_bytes, i18n) })}
        </p>
      )}
      {waiting && (
        <button disabled={busy} onClick={() => void run(() => finish(waiting.id, waiting.name))}>
          {t("files.checkAgain", { name: waiting.name })}
        </button>
      )}
      {list && (
        <form onSubmit={upload}>
          <label>
            {t("files.choose")}
            <input
              type="file"
              accept={list.allowed_types.join(",")}
              onChange={(e) => setChosen(e.target.files?.[0] ?? null)}
            />
          </label>
          <button type="submit" disabled={!chosen || busy}>
            {t("files.upload")}
          </button>
          <p>{t("files.upTo", { size: formatBytes(list.max_bytes, i18n) })}</p>
        </form>
      )}
      {list?.files.length === 0 && <p>{t("files.none")}</p>}
      {list && list.files.length > 0 && (
        <ul>
          {list.files.map((f) => (
            <li key={f.id}>
              {f.filename} ({formatBytes(f.size, i18n)}, {date(f.created_at)}){" "}
              <button disabled={busy} onClick={() => download(f)}>
                {t("files.download")}
              </button>
              {canDeleteFiles(org.role) && (
                <button disabled={busy} onClick={() => remove(f)}>
                  {t("common.delete")}
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
