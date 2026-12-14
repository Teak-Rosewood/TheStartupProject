/** A date for readers, in the article's language when given (falls back to the browser's). */
export function formatDate(iso: string | null | undefined, lang?: string): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  try {
    return new Intl.DateTimeFormat(lang, { dateStyle: "long" }).format(d);
  } catch {
    return new Intl.DateTimeFormat(undefined, { dateStyle: "long" }).format(d);
  }
}

/** Only web and site-relative addresses reach an `src` or `href`; anything else (javascript:, data:) is dropped. */
export function safeUrl(value: unknown): string | undefined {
  if (typeof value !== "string" || !value) return undefined;
  if (value.startsWith("/") && !value.startsWith("//")) return value;
  try {
    const u = new URL(value);
    return u.protocol === "https:" || u.protocol === "http:" ? u.toString() : undefined;
  } catch {
    return undefined;
  }
}

export const str = (v: unknown): string => (typeof v === "string" ? v : "");
