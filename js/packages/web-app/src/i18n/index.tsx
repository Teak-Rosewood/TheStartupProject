import { createContext, Fragment, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { createI18n, english, isLoaded, loadLanguage, type I18n, type Lang } from "./translate";

export * from "./translate";

const Ctx = createContext<I18n>(english);

/** The translator for the current language. Outside a provider it is English. */
export const useI18n = () => useContext(Ctx);

export function I18nProvider({ lang, children }: { lang: Lang; children: ReactNode }) {
  const [, setFetched] = useState<Lang>();
  // English until the catalogue arrives, and for good if it can't be fetched.
  const shown = isLoaded(lang) ? lang : "en";
  const i18n = useMemo(() => createI18n(shown), [shown]);
  useEffect(() => {
    if (!isLoaded(lang)) loadLanguage(lang).then(() => setFetched(lang), () => undefined);
  }, [lang]);
  useEffect(() => {
    document.documentElement.lang = shown;
  }, [shown]);
  return <Ctx.Provider value={i18n}>{children}</Ctx.Provider>;
}

/**
 * A translated sentence with elements inside it: `rich(t("x.y"), { link: <a/> })` puts the element
 * where the message has `{link}`, so each language can order the sentence its own way.
 */
export function rich(message: string, parts: Record<string, ReactNode>): ReactNode[] {
  return message.split(/(\{\w+\})/).map((piece, n) => {
    const name = /^\{(\w+)\}$/.exec(piece)?.[1];
    return name && Object.hasOwn(parts, name) ? <Fragment key={n}>{parts[name]}</Fragment> : piece;
  });
}
