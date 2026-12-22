import { en } from "./en";

/** Every string the web app shows. `en.ts` is the source; other catalogues must have the same keys. */
export type MessageKey = keyof typeof en;
/** Messages with `.one` and `.other` forms are used by their stem, with a `count`. */
export type PluralKey = { [K in MessageKey]: K extends `${infer Stem}.other` ? Stem : never }[MessageKey];
export type Catalogue = Record<MessageKey, string>;
export type Params = Record<string, string | number>;

export type Lang = "en";
export const CATALOGUES: Record<Lang, Catalogue> = { en };
/** Each language under its own name, so people can find theirs whatever the app is showing. */
export const LANGUAGE_NAMES: Record<Lang, string> = { en: "English" };
/** Used for dates and numbers when the browser lists no region for the chosen language. */
const DEFAULT_LOCALE: Record<Lang, string> = { en: "en-IN" };

export const isLang = (v: unknown): v is Lang => typeof v === "string" && Object.hasOwn(CATALOGUES, v);
const base = (tag: string) => tag.split("-")[0].toLowerCase();

export const browserLanguages = (): readonly string[] => (typeof navigator === "undefined" ? [] : (navigator.languages ?? []));

/** The language someone chose; else the first of the browser's we have; else English. */
export function pickLang(saved: string | null | undefined, browser: readonly string[] = browserLanguages()): Lang {
  if (isLang(saved)) return saved;
  return browser.map(base).find(isLang) ?? "en";
}

/** The browser's own locale when it matches the language (so en-GB dates stay en-GB). */
export function pickLocale(lang: Lang, browser: readonly string[] = browserLanguages()): string {
  return browser.find((tag) => base(tag) === lang) ?? DEFAULT_LOCALE[lang];
}

export interface I18n {
  lang: Lang;
  locale: string;
  /** The message for `key`, with `{name}` placeholders filled. Placeholders with no value are left in place. */
  t: (key: MessageKey | PluralKey, params?: Params) => string;
  /** The message for a value the API sends, such as a state or a role; the value itself if there is none. */
  label: (group: string, value: string) => string;
  date: (at: string | Date) => string;
  dateTime: (at: string | Date) => string;
  number: (value: number) => string;
  /** `minor` is in the currency's smallest unit (paise, cents). */
  money: (minor: number, currency: string) => string;
}

export function createI18n(lang: Lang, locale: string = pickLocale(lang)): I18n {
  const catalogue: Partial<Record<string, string>> = CATALOGUES[lang];
  const fallback: Partial<Record<string, string>> = en;
  const plurals = new Intl.PluralRules(locale);
  const number = (value: number) => value.toLocaleString(locale);
  const find = (key: string) => catalogue[key] ?? fallback[key];

  const t: I18n["t"] = (key, params = {}) => {
    const form = typeof params.count === "number" && find(`${key}.other`) !== undefined;
    const message = form
      ? (find(`${key}.${plurals.select(params.count as number)}`) ?? find(`${key}.other`)!)
      : (find(key) ?? key);
    return message.replace(/\{(\w+)\}/g, (hole, name: string) => {
      if (!Object.hasOwn(params, name)) return hole;
      const value = params[name];
      return name === "count" && typeof value === "number" ? number(value) : String(value);
    });
  };

  return {
    lang,
    locale,
    t,
    label: (group, value) => find(`${group}.${value}`) ?? value,
    date: (at) => new Date(at).toLocaleDateString(locale),
    dateTime: (at) => new Date(at).toLocaleString(locale),
    number,
    money: (minor, currency) => new Intl.NumberFormat(locale, { style: "currency", currency }).format(minor / 100),
  };
}

/** What helpers outside a component use when no one passes them a translator. */
export const english = createI18n("en");
