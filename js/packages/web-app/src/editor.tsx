import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { fromText, slugify, toText } from "./blocks";
import { rich, useI18n } from "./i18n";
import type { Block, ItemDetail } from "./cms";
import { StateBadge, useAsync, useCms } from "./stories";
import { Topics } from "./topics";
import { AddLanguage, Variants } from "./variants";

const message = (e: unknown) => (e instanceof Error ? e.message : String(e));
const AUTHOR_KINDS = ["human", "mixed", "ai"] as const;
/** Saving new content while a story is in these states sends it back to draft (see tsp.cms). */
const RESETS_REVIEW = ["in_review", "approved", "scheduled"];

/** Start a story: the slug follows the title until it is edited by hand. */
export function NewStory() {
  const { orgId, cms } = useCms();
  const { t } = useI18n();
  const nav = useNavigate();
  const [title, setTitle] = useState("");
  const [slug, setSlug] = useState("");
  const [slugEdited, setSlugEdited] = useState(false);
  const [type, setType] = useState("article");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const create = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      const item = await cms.create({ type, slug: slug || slugify(title) });
      nav(`/orgs/${orgId}/stories/${item.id}`, { state: { title } });
    } catch (x) {
      setErr(message(x));
      setBusy(false);
    }
  };
  return (
    <section>
      <p>
        <Link to={`/orgs/${orgId}/stories`}>{t("review.allStories")}</Link>
      </p>
      <h1>{t("newStory.title")}</h1>
      <form onSubmit={create} className="editor">
        <label>
          {t("newStory.storyTitle")}{" "}
          <input
            value={title}
            required
            onChange={(e) => {
              setTitle(e.target.value);
              if (!slugEdited) setSlug(slugify(e.target.value));
            }}
          />
        </label>
        <label>
          {t("newStory.slug")}{" "}
          <input
            value={slug}
            required
            maxLength={200}
            pattern="[a-z0-9][a-z0-9-]*"
            title={t("newStory.slugHelp")}
            onChange={(e) => {
              setSlugEdited(true);
              setSlug(e.target.value);
            }}
          />
        </label>
        <label>
          {t("newStory.type")} <input value={type} required onChange={(e) => setType(e.target.value)} />
        </label>
        {err && <p role="alert">{err}</p>}
        <button disabled={busy}>{t("newStory.create")}</button>
      </form>
    </section>
  );
}

interface Draft {
  title: string;
  summary: string;
  text: string;
  authorKind: string;
  aiNote: string;
  changeNote: string;
}

/**
 * Edit a story's content in one language (`?lang=`, the primary language by default): each save
 * stores a new version; submitting sends it to review. A language the story does not have yet
 * starts from the primary language's text.
 */
export function StoryEditor() {
  const { itemId = "" } = useParams();
  const { orgId, cms } = useCms();
  const { t } = useI18n();
  const location = useLocation();
  const item = useAsync<ItemDetail>(() => cms.get(itemId), [cms, itemId]);
  const [params] = useSearchParams();
  const primary = item.data?.lang;
  const lang = params.get("lang") || primary;
  const variant = item.data?.variants?.find((v) => v.lang === lang);
  const versionId = (lang === primary ? item.data?.current_version_id : variant?.version_id) ?? null;
  // A new language starts from the primary language's current text.
  const translating = !!item.data && lang !== primary && !variant;
  const sourceId = translating ? (item.data?.current_version_id ?? null) : versionId;
  const formKey = `${lang}:${versionId ?? (translating ? `from:${sourceId}` : "new")}`;
  const [loadedFor, setLoadedFor] = useState<string | null | undefined>(undefined);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [kept, setKept] = useState<Block[]>([]);
  const [disclosures, setDisclosures] = useState<Block[]>([]);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [status, setStatus] = useState<string | null>(null);
  const saved = useRef<string | null>(null); // the version this form saved last, while it still holds its text
  const edits = useRef(0);
  // True while the form still holds another language's or version's text.
  const stale = loadedFor !== formKey && !(versionId !== null && saved.current === versionId);

  // Load the current version into the form once per version the form has not seen yet.
  useEffect(() => {
    if (!item.data || loadedFor === formKey) return;
    if (versionId && saved.current === versionId) {
      setLoadedFor(formKey);
      return;
    }
    let live = true;
    const fresh = (title: string): Draft => ({ title, summary: "", text: "", authorKind: "human", aiNote: "", changeNote: "" });
    if (!sourceId) {
      saved.current = null;
      setDraft(fresh(translating ? "" : ((location.state as { title?: string } | null)?.title ?? "")));
      setKept([]);
      setDisclosures([]);
      setLoadedFor(formKey);
      setDirty(false);
      return;
    }
    cms.version(itemId, sourceId).then(
      (v) => {
        if (!live) return;
        const { text, kept } = toText(v.body as Block[]);
        const ai = (v.disclosures as Block[]).find((d) => d.type === "ai_assistance");
        saved.current = null;
        setDraft({
          title: v.title,
          summary: v.summary,
          text,
          authorKind: v.author_kind,
          aiNote: typeof ai?.text === "string" ? ai.text : "",
          changeNote: "",
        });
        setKept(kept);
        setDisclosures(v.disclosures as Block[]);
        setLoadedFor(formKey);
        setDirty(translating);
        if (translating) setStatus(t("editor.startsFrom", { lang: lang!, source: v.lang }));
      },
      (e) => live && setErr(message(e)),
    );
    return () => {
      live = false;
    };
  }, [cms, itemId, item.data, versionId, sourceId, translating, formKey, lang, loadedFor, location.state, t]);

  const edit = (patch: Partial<Draft>) => {
    edits.current += 1;
    setDraft((d) => (d ? { ...d, ...patch } : d));
    setDirty(true);
    setStatus(null);
  };

  const saveVersion = async () => {
    const it = item.data!;
    const d = draft!;
    const others = disclosures.filter((x) => x.type !== "ai_assistance");
    const ai = d.authorKind !== "human" && d.aiNote.trim() ? [{ type: "ai_assistance", text: d.aiNote.trim() }] : [];
    const sent = edits.current;
    const ref = await cms.save(itemId, {
      lang: lang ?? it.lang,
      title: d.title,
      summary: d.summary,
      body: fromText(d.text, kept),
      author_kind: d.authorKind,
      disclosures: [...others, ...ai],
      change_note: d.changeNote,
    });
    setDisclosures([...others, ...ai]);
    saved.current = ref.id;
    // Anything typed while the save was on its way is still unsaved.
    if (edits.current === sent) {
      setDirty(false);
      setDraft((x) => (x ? { ...x, changeNote: "" } : x));
    }
    return ref;
  };

  const run = (fn: () => Promise<string>) => async (e?: FormEvent) => {
    e?.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      setStatus(await fn());
      item.reload();
    } catch (x) {
      setErr(message(x));
    } finally {
      setBusy(false);
    }
  };
  const save = run(async () => t("editor.saved", { number: (await saveVersion()).number }));
  const submit = run(async () => {
    if (dirty || !versionId) await saveVersion();
    await cms.submit(itemId);
    return t("editor.sent");
  });

  if (item.error) return <p role="alert">{item.error}</p>;
  const it = item.data;
  if (!it || !draft || stale) return err ? <p role="alert">{err}</p> : <p>{t("common.loading")}</p>;
  return (
    <section>
      <p>
        <Link to={`/orgs/${orgId}/stories`}>{t("review.allStories")}</Link> ·{" "}
        <Link to={`/orgs/${orgId}/stories/${itemId}/review`}>{t("editor.reviewView")}</Link>
      </p>
      <h1>{draft.title || it.slug}</h1>
      <p>
        <StateBadge state={it.state} /> · {it.type} · {it.slug} · {t("editor.savedVersions", { count: it.versions.length })}
        {lang && lang !== it.lang && <> · {rich(t("editor.editing"), { lang: <strong>{lang}</strong> })}</>}
        {dirty && <> · <strong>{t("editor.unsaved")}</strong></>}
      </p>
      {RESETS_REVIEW.includes(it.state) && (
        <p className="note">{t("editor.resets")}</p>
      )}
      {it.published_version_id && (
        <p className="note">{t("editor.readersKeep")}</p>
      )}
      <form onSubmit={save} className="editor">
        <label>
          {t("newStory.storyTitle")} <input value={draft.title} required onChange={(e) => edit({ title: e.target.value })} />
        </label>
        <label>
          {t("editor.summary")} <textarea value={draft.summary} onChange={(e) => edit({ summary: e.target.value })} />
        </label>
        <label>
          {t("editor.story")}{" "}
          <textarea
            className="body"
            value={draft.text}
            onChange={(e) => edit({ text: e.target.value })}
            aria-describedby="body-help"
          />
        </label>
        <small id="body-help">{t("editor.help")}</small>
        {kept.length > 0 && (
          <p className="note">
            {t("editor.kept", { count: kept.length, types: [...new Set(kept.map((b) => String(b.type ?? "block")))].join(", ") })}
          </p>
        )}
        <label>
          {t("editor.who")}{" "}
          <select value={draft.authorKind} onChange={(e) => edit({ authorKind: e.target.value })}>
            {AUTHOR_KINDS.map((k) => (
              <option key={k} value={k}>
                {t(`authoring.${k}`)}
              </option>
            ))}
          </select>
        </label>
        {draft.authorKind !== "human" && (
          <label>
            {t("editor.aiNote")}{" "}
            <textarea value={draft.aiNote} onChange={(e) => edit({ aiNote: e.target.value })} />
          </label>
        )}
        <label>
          {t("editor.changeNote")} <input value={draft.changeNote} onChange={(e) => edit({ changeNote: e.target.value })} />
        </label>
        {err && <p role="alert">{err}</p>}
        {status && <p role="status">{status}</p>}
        <p className="buttons">
          <button disabled={busy || !dirty}>{t("editor.save")}</button>{" "}
          {it.state === "draft" && (
            <button type="button" disabled={busy} onClick={() => void submit()}>
              {t("editor.submit")}
            </button>
          )}
        </p>
      </form>
      <Topics key={it.id} cms={cms} item={it} onChange={item.reload} />
      <Variants item={it} onChange={item.reload} current={lang} busy={busy || dirty} />
      <AddLanguage item={it} onChange={item.reload} />
    </section>
  );
}
