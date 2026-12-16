import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import type { ItemDetail } from "./cms";
import { message, useCms } from "./stories";

const VARIANT_LABELS: Record<string, string> = { draft: "Draft", ready: "Ready", published: "Published" };
/** Language codes such as `hi`, `pt-BR` or `zh-Hant`. */
export const LANG_PATTERN = "[a-zA-Z]{2,3}(-[a-zA-Z0-9]{2,8})*";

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
export function AddLanguage({ item }: { item: ItemDetail }) {
  const { orgId } = useCms();
  const nav = useNavigate();
  const [lang, setLang] = useState("");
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
      <button>Start translation</button>
    </form>
  );
}
