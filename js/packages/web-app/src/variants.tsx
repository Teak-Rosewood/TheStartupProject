import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import type { CmsApi, ItemDetail } from "./cms";
import { message, useCms } from "./stories";

const VARIANT_LABELS: Record<string, string> = { draft: "Draft", ready: "Ready", published: "Published" };
/** Language codes such as `hi`, `pt-BR` or `zh-Hant`. */
export const LANG_PATTERN = "[a-zA-Z]{2,3}(-[a-zA-Z0-9]{2,8})*";

/** What to tell an editor after a machine translation: it still needs a person, and any glossary terms it lost. */
export function translationNote(lang: string, missing: string[]): string {
  const base = `Drafted ${lang} by machine translation, marked as AI-written. Someone still checks it and marks it ready.`;
  return missing.length ? `${base} The translation didn't keep these glossary terms: ${missing.join(", ")}.` : base;
}

/** The API's answer when no translation model is configured, put plainly. */
const NOT_SET_UP = "machine translation is not set up";

async function machineTranslate(cms: CmsApi, itemId: string, lang: string): Promise<string> {
  try {
    const t = await cms.translate(itemId, lang);
    return translationNote(t.variant.lang, t.missing_terms);
  } catch (e) {
    if (e instanceof Error && e.message === NOT_SET_UP) throw new Error("Machine translation isn't set up on this server.");
    throw e;
  }
}

/**
 * The story's languages: the primary one first, each with its state, a link to edit it, and a
 * button to mark a draft ready. `current` is the language open in the editor, if any.
 */
export function Variants({
  item,
  onChange,
  current,
  busy = false,
}: {
  item: ItemDetail;
  onChange: () => void;
  current?: string;
  busy?: boolean;
}) {
  const { orgId, cms } = useCms();
  const [working, setWorking] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const variants = item.variants ?? [];
  if (variants.length === 0) return null;
  const retranslate = async (lang: string) => {
    if (
      !window.confirm(
        `Save a new machine-translated version of ${lang} from the ${item.lang} text? Earlier ${lang} versions are kept.`,
      )
    )
      return;
    setWorking(true);
    setErr(null);
    setDone(null);
    try {
      setDone(await machineTranslate(cms, item.id, lang));
      onChange();
    } catch (e) {
      setErr(message(e));
    } finally {
      setWorking(false);
    }
  };
  const ready = async (lang: string) => {
    setWorking(true);
    setErr(null);
    setDone(null);
    try {
      await cms.markVariantReady(item.id, lang);
      setDone(`${lang} marked ready.`);
      onChange();
    } catch (e) {
      setErr(message(e));
    } finally {
      setWorking(false);
    }
  };
  return (
    <div className="variants">
      <h2>Languages</h2>
      <table>
        <thead>
          <tr>
            <th>Language</th>
            <th>State</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {variants.map((v) => (
            <tr key={v.lang}>
              <td>
                {v.lang}
                {v.lang === item.lang && " (primary)"}
              </td>
              <td>{VARIANT_LABELS[v.state] ?? v.state}</td>
              <td>
                {v.lang === current ? (
                  <em>Open here</em>
                ) : (
                  <Link to={`/orgs/${orgId}/stories/${item.id}?lang=${encodeURIComponent(v.lang)}`}>Edit {v.lang}</Link>
                )}{" "}
                {v.state === "draft" && (
                  <button disabled={busy || working} onClick={() => void ready(v.lang)}>
                    Mark {v.lang} ready
                  </button>
                )}{" "}
                {v.state === "draft" && v.lang !== item.lang && (
                  <button disabled={busy || working} onClick={() => void retranslate(v.lang)}>
                    Translate {v.lang} again with AI
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {err && <p role="alert">{err}</p>}
      {done && <p role="status">{done}</p>}
    </div>
  );
}

/** Open the editor on a language the story does not have yet; it starts from the primary text. */
export function AddLanguage({ item, onChange }: { item: ItemDetail; onChange?: () => void }) {
  const { orgId, cms } = useCms();
  const nav = useNavigate();
  const [lang, setLang] = useState("");
  const [working, setWorking] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const code = lang.trim();
  const valid = new RegExp(`^${LANG_PATTERN}$`).test(code);
  const draftWithAi = async () => {
    if (!valid || code === item.lang) return;
    setWorking(true);
    setErr(null);
    setDone(null);
    try {
      setDone(await machineTranslate(cms, item.id, code));
      setLang("");
      onChange?.();
    } catch (e) {
      setErr(message(e));
    } finally {
      setWorking(false);
    }
  };
  const add = (e: FormEvent) => {
    e.preventDefault();
    const code = lang.trim();
    if (!code) return;
    setLang("");
    nav(`/orgs/${orgId}/stories/${item.id}?lang=${encodeURIComponent(code)}`);
  };
  return (
    <form onSubmit={add} className="add-language">
      <label>
        Add a language (code such as hi or pt-BR){" "}
        <input value={lang} pattern={LANG_PATTERN} maxLength={35} onChange={(e) => setLang(e.target.value)} />
      </label>{" "}
      <button>Start translation</button>{" "}
      <button type="button" disabled={working || !valid || code === item.lang} onClick={() => void draftWithAi()}>
        Draft with AI translation
      </button>
      {err && <p role="alert">{err}</p>}
      {done && <p role="status">{done}</p>}
    </form>
  );
}
