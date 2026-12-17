import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { fromText, slugify, toText } from "./blocks";
import type { Block, ItemDetail } from "./cms";
import { StateBadge, useAsync, useCms } from "./stories";
import { AddLanguage, Variants } from "./variants";

const message = (e: unknown) => (e instanceof Error ? e.message : String(e));
const AUTHOR_KINDS = [
  ["human", "Written by people"],
  ["mixed", "Written with AI help"],
  ["ai", "Written by AI, checked by people"],
] as const;
/** Saving new content while a story is in these states sends it back to draft (see tsp.cms). */
const RESETS_REVIEW = ["in_review", "approved", "scheduled"];

/** Start a story: the slug follows the title until it is edited by hand. */
export function NewStory() {
  const { orgId, cms } = useCms();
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
        <Link to={`/orgs/${orgId}/stories`}>All stories</Link>
      </p>
      <h1>New story</h1>
      <form onSubmit={create} className="editor">
        <label>
          Title{" "}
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
          Address (slug){" "}
          <input
            value={slug}
            required
            maxLength={200}
            pattern="[a-z0-9][a-z0-9-]*"
            title="Lower-case letters, digits and hyphens"
            onChange={(e) => {
              setSlugEdited(true);
              setSlug(e.target.value);
            }}
          />
        </label>
        <label>
          Type <input value={type} required onChange={(e) => setType(e.target.value)} />
        </label>
        {err && <p role="alert">{err}</p>}
        <button disabled={busy}>Create and start writing</button>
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
  const savedHere = useRef(new Set<string>()); // versions this form saved: it already holds them

  // Load the current version into the form once per version the form has not seen yet.
  useEffect(() => {
    if (!item.data || loadedFor === formKey) return;
    if (versionId && savedHere.current.has(versionId)) {
      setLoadedFor(formKey);
      return;
    }
    let live = true;
    const fresh = (title: string): Draft => ({ title, summary: "", text: "", authorKind: "human", aiNote: "", changeNote: "" });
    if (!sourceId) {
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
        if (translating) setStatus(`This ${lang} version starts from the ${v.lang} text. Translate it, then save.`);
      },
      (e) => live && setErr(message(e)),
    );
    return () => {
      live = false;
    };
  }, [cms, itemId, item.data, versionId, sourceId, translating, formKey, lang, loadedFor, location.state]);

  const edit = (patch: Partial<Draft>) => {
    setDraft((d) => (d ? { ...d, ...patch } : d));
    setDirty(true);
    setStatus(null);
  };

  const saveVersion = async () => {
    const it = item.data!;
    const d = draft!;
    const others = disclosures.filter((x) => x.type !== "ai_assistance");
    const ai = d.authorKind !== "human" && d.aiNote.trim() ? [{ type: "ai_assistance", text: d.aiNote.trim() }] : [];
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
    savedHere.current.add(ref.id);
    setDirty(false);
    setDraft((x) => (x ? { ...x, changeNote: "" } : x));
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
  const save = run(async () => `Saved as version ${(await saveVersion()).number}.`);
  const submit = run(async () => {
    if (dirty || !versionId) await saveVersion();
    await cms.submit(itemId);
    return "Sent for review.";
  });

  if (item.error) return <p role="alert">{item.error}</p>;
  const it = item.data;
  if (!it || !draft) return err ? <p role="alert">{err}</p> : <p>Loading…</p>;
  return (
    <section>
      <p>
        <Link to={`/orgs/${orgId}/stories`}>All stories</Link> ·{" "}
        <Link to={`/orgs/${orgId}/stories/${itemId}/review`}>Review view</Link>
      </p>
      <h1>{draft.title || it.slug}</h1>
      <p>
        <StateBadge state={it.state} /> · {it.type} · {it.slug} · {it.versions.length} saved version
        {it.versions.length === 1 ? "" : "s"}
        {lang && lang !== it.lang && <> · editing the <strong>{lang}</strong> version</>}
        {dirty && <> · <strong>unsaved changes</strong></>}
      </p>
      {RESETS_REVIEW.includes(it.state) && (
        <p className="note">Saving changes sends this story back to draft, and it needs review again.</p>
      )}
      {it.published_version_id && (
        <p className="note">Readers keep seeing the published version until a reviewer publishes the new one.</p>
      )}
      <form onSubmit={save} className="editor">
        <label>
          Title <input value={draft.title} required onChange={(e) => edit({ title: e.target.value })} />
        </label>
        <label>
          Summary <textarea value={draft.summary} onChange={(e) => edit({ summary: e.target.value })} />
        </label>
        <label>
          Story{" "}
          <textarea
            className="body"
            value={draft.text}
            onChange={(e) => edit({ text: e.target.value })}
            aria-describedby="body-help"
          />
        </label>
        <small id="body-help">Leave a blank line between paragraphs. Start a line with "## " for a heading ("### " for a smaller one), "&gt; " for a quote (a last line "&gt; — Name" says who said it), and "- " or "1. " for list items.</small>
        {kept.length > 0 && (
          <p className="note">
            This story also has {kept.length} block{kept.length === 1 ? "" : "s"} the text editor cannot show (
            {[...new Set(kept.map((b) => String(b.type ?? "block")))].join(", ")}). Each shows as a [[block …]] line: move
            the line to move the block. A block whose line is removed is kept at the end.
          </p>
        )}
        <label>
          Who wrote it{" "}
          <select value={draft.authorKind} onChange={(e) => edit({ authorKind: e.target.value })}>
            {AUTHOR_KINDS.map(([k, label]) => (
              <option key={k} value={k}>
                {label}
              </option>
            ))}
          </select>
        </label>
        {draft.authorKind !== "human" && (
          <label>
            AI disclosure shown to readers (required to publish){" "}
            <textarea value={draft.aiNote} onChange={(e) => edit({ aiNote: e.target.value })} />
          </label>
        )}
        <label>
          Change note (for editors) <input value={draft.changeNote} onChange={(e) => edit({ changeNote: e.target.value })} />
        </label>
        {err && <p role="alert">{err}</p>}
        {status && <p role="status">{status}</p>}
        <p className="buttons">
          <button disabled={busy || !dirty}>Save</button>{" "}
          {it.state === "draft" && (
            <button type="button" disabled={busy} onClick={() => void submit()}>
              Submit for review
            </button>
          )}
        </p>
      </form>
      <Variants item={it} onChange={item.reload} current={lang} busy={busy || dirty} />
      <AddLanguage item={it} onChange={item.reload} />
    </section>
  );
}
