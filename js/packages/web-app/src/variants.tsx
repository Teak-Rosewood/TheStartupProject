import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import type { CmsApi, ItemDetail } from "./cms";
import { useI18n } from "./i18n";
import { english, type I18n } from "./i18n/translate";
import { message, useCms } from "./stories";

/** Language codes such as `hi`, `pt-BR` or `zh-Hant`. */
export const LANG_PATTERN = "[a-zA-Z]{2,3}(-[a-zA-Z0-9]{2,8})*";

/** What to tell an editor after a machine translation: it still needs a person, and any glossary terms it lost. */
export function translationNote(lang: string, missing: string[], { t }: I18n = english): string {
  const base = t("variants.drafted", { lang });
  return missing.length ? `${base} ${t("variants.missingTerms", { terms: missing.join(", ") })}` : base;
}

/** The API's answer when no translation model is configured, put plainly. */
const NOT_SET_UP = "machine translation is not set up";

async function machineTranslate(cms: CmsApi, itemId: string, lang: string, i18n: I18n): Promise<string> {
  try {
    const done = await cms.translate(itemId, lang);
    return translationNote(done.variant.lang, done.missing_terms, i18n);
  } catch (e) {
    if (e instanceof Error && e.message === NOT_SET_UP) throw new Error(i18n.t("variants.notSetUp"));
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
  const i18n = useI18n();
  const { t, label } = i18n;
  const [working, setWorking] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const variants = item.variants ?? [];
  if (variants.length === 0) return null;
  const retranslate = async (lang: string) => {
    if (!window.confirm(t("variants.confirm", { lang, source: item.lang }))) return;
    setWorking(true);
    setErr(null);
    setDone(null);
    try {
      setDone(await machineTranslate(cms, item.id, lang, i18n));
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
      setDone(t("variants.markedReady", { lang }));
      onChange();
    } catch (e) {
      setErr(message(e));
    } finally {
      setWorking(false);
    }
  };
  return (
    <div className="variants">
      <h2>{t("variants.title")}</h2>
      <table>
        <thead>
          <tr>
            <th>{t("variants.language")}</th>
            <th>{t("variants.state")}</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {variants.map((v) => (
            <tr key={v.lang}>
              <td>
                {v.lang}
                {v.lang === item.lang && ` ${t("variants.primary")}`}
              </td>
              <td>{label("variantState", v.state)}</td>
              <td>
                {v.lang === current ? (
                  <em>{t("variants.openHere")}</em>
                ) : (
                  <Link to={`/orgs/${orgId}/stories/${item.id}?lang=${encodeURIComponent(v.lang)}`}>{t("variants.edit", { lang: v.lang })}</Link>
                )}{" "}
                {v.state === "draft" && (
                  <button disabled={busy || working} onClick={() => void ready(v.lang)}>
                    {t("variants.markReady", { lang: v.lang })}
                  </button>
                )}{" "}
                {v.state === "draft" && v.lang !== item.lang && (
                  <button disabled={busy || working} onClick={() => void retranslate(v.lang)}>
                    {t("variants.retranslate", { lang: v.lang })}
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
  const i18n = useI18n();
  const { t } = i18n;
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
      setDone(await machineTranslate(cms, item.id, code, i18n));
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
        {t("variants.add")}{" "}
        <input value={lang} pattern={LANG_PATTERN} maxLength={35} onChange={(e) => setLang(e.target.value)} />
      </label>{" "}
      <button>{t("variants.start")}</button>{" "}
      <button type="button" disabled={working || !valid || code === item.lang} onClick={() => void draftWithAi()}>
        {t("variants.draftAi")}
      </button>
      {err && <p role="alert">{err}</p>}
      {done && <p role="status">{done}</p>}
    </form>
  );
}
