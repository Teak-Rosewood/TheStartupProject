import { useEffect, useState } from "react";
import { useI18n } from "./i18n";

export interface Entry {
  date: string; // YYYY-MM-DD
  title: string;
  body: string;
}

/** The browser remembers the newest entry it has shown; nothing about it is sent anywhere. */
export const SEEN_KEY = "tsp:whats-new-seen";
const SHOWN = 10;
const DATE = /^\d{4}-\d{2}-\d{2}$/;

/** Entries from /app/whats-new.json, newest first. A missing or malformed file shows nothing. */
export async function loadWhatsNew(fetcher: typeof fetch = fetch): Promise<Entry[]> {
  try {
    const res = await fetcher(`${import.meta.env.BASE_URL}whats-new.json`, { cache: "no-cache" });
    if (!res.ok) return [];
    const data = (await res.json()) as { entries?: unknown };
    if (!Array.isArray(data.entries)) return [];
    return data.entries
      .filter(
        (e): e is Entry =>
          !!e &&
          typeof e === "object" &&
          typeof (e as Entry).date === "string" &&
          DATE.test((e as Entry).date) &&
          typeof (e as Entry).title === "string" &&
          typeof (e as Entry).body === "string",
      )
      .sort((a, b) => b.date.localeCompare(a.date))
      .slice(0, SHOWN);
  } catch {
    return [];
  }
}

function seen(): string {
  try {
    return localStorage.getItem(SEEN_KEY) ?? "";
  } catch {
    return "";
  }
}

/** True when the newest entry is newer than the last one this browser has shown. */
export const hasUnseen = (entries: Entry[], lastSeen: string) => entries.length > 0 && entries[0].date > lastSeen;

/** A "What's new" button in the header, marked while there is an entry this browser has not shown. */
export function WhatsNew({ fetcher }: { fetcher?: typeof fetch }) {
  const [entries, setEntries] = useState<Entry[]>([]);
  const [open, setOpen] = useState(false);
  const [lastSeen, setLastSeen] = useState(seen);
  const { t, date } = useI18n();

  useEffect(() => {
    let live = true;
    loadWhatsNew(fetcher).then((e) => live && setEntries(e));
    return () => {
      live = false;
    };
  }, [fetcher]);

  if (entries.length === 0) return null;
  const unseen = hasUnseen(entries, lastSeen);

  function show() {
    setOpen(true);
    try {
      localStorage.setItem(SEEN_KEY, entries[0].date);
    } catch {
      // private mode: the mark comes back next visit, which is harmless
    }
    setLastSeen(entries[0].date);
  }

  if (!open) {
    return (
      <button onClick={show} aria-label={unseen ? t("whatsNew.unseen") : t("whatsNew.title")}>
        {t("whatsNew.title")}
        {unseen ? " •" : ""}
      </button>
    );
  }
  return (
    <section aria-label={t("whatsNew.title")}>
      <ul>
        {entries.map((e) => (
          <li key={`${e.date}-${e.title}`}>
            <b>{e.title}</b> <time dateTime={e.date}>{date(`${e.date}T00:00:00`)}</time>
            <p>{e.body}</p>
          </li>
        ))}
      </ul>
      <button onClick={() => setOpen(false)}>{t("common.close")}</button>
    </section>
  );
}
