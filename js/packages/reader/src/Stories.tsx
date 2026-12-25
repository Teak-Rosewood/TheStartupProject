import { useCallback, useEffect, useId, useRef, useState, type FormEvent } from "react";
import { formatDate, safeUrl } from "./format.js";
import type { MonthCount, StoryActions, StoryFilters, StorySummary, TopicCount } from "./types.js";

export const STORY_LABELS = {
  search: "Search stories",
  submit: "Search",
  topics: "Topics",
  all: "All",
  month: "Month",
  anyMonth: "Any month",
  empty: "No stories match.",
  more: "Load more",
  related: "Related stories",
  failed: "That did not work. Please try again.",
  minutes: (n: number) => `${n} min read`,
};
export type StoryLabels = typeof STORY_LABELS;

export interface StoryCardsProps {
  stories: StorySummary[];
  /** The product's address for a story; only web and site-relative ones become links. */
  href: (story: StorySummary) => string;
  labels?: Partial<StoryLabels>;
}

/** Published stories as a list of title, summary, date and reading time. */
export function StoryCards({ stories, href, labels }: StoryCardsProps) {
  const l = { ...STORY_LABELS, ...labels };
  return (
    <ul className="tsp-reader-stories">
      {stories.map((s) => {
        const url = safeUrl(href(s));
        return (
          <li key={s.id} className="tsp-reader-story" lang={s.lang}>
            <h3>{url ? <a href={url}>{s.title}</a> : s.title}</h3>
            {s.summary && <p>{s.summary}</p>}
            <p className="tsp-reader-meta">
              {s.published_at && <time dateTime={s.published_at}>{formatDate(s.published_at, s.lang)}</time>}
              <span>{l.minutes(Math.max(1, Math.round(s.reading_seconds / 60)))}</span>
            </p>
          </li>
        );
      })}
    </ul>
  );
}

/** "2026-12" as "December 2026" in the reader's language. */
function monthName(month: string, lang?: string): string {
  const d = new Date(`${month}-15T00:00:00Z`);
  if (Number.isNaN(d.getTime())) return month;
  try {
    return new Intl.DateTimeFormat(lang, { month: "long", year: "numeric", timeZone: "UTC" }).format(d);
  } catch {
    return month;
  }
}

export interface StoryListProps {
  actions: StoryActions;
  href: (story: StorySummary) => string;
  /** The filters to start with, e.g. from the page's address. Change the component's `key` to reset them. */
  initial?: StoryFilters;
  /** Called when the reader changes a filter, so the product can put it in the address. */
  onFilters?: (filters: StoryFilters) => void;
  pageSize?: number;
  lang?: string;
  labels?: Partial<StoryLabels>;
}

/** An archive page: search, topic and month filters over the published stories, newest first. */
export function StoryList({ actions, href, initial, onFilters, pageSize = 20, lang, labels }: StoryListProps) {
  const l = { ...STORY_LABELS, ...labels };
  const [filters, setFilters] = useState<StoryFilters>(initial ?? {});
  const [text, setText] = useState(initial?.q ?? "");
  const [stories, setStories] = useState<StorySummary[]>([]);
  const [total, setTotal] = useState(0);
  const [topics, setTopics] = useState<TopicCount[]>([]);
  const [months, setMonths] = useState<MonthCount[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const latest = useRef(0);
  const searchId = useId();
  const monthId = useId();
  const { q, topic, month } = filters;

  const load = useCallback(
    async (offset: number) => {
      // Only the newest request may draw: an older, slower answer is dropped.
      const request = ++latest.current;
      setLoading(true);
      setError(null);
      if (!offset) setStories([]);
      try {
        const page = await actions.stories({ q, topic, month, limit: pageSize, offset });
        if (request !== latest.current) return;
        setStories((prev) => (offset ? [...prev, ...page.stories] : page.stories));
        setTotal(page.total);
      } catch (e) {
        if (request !== latest.current) return;
        setTotal(0);
        setError((e as Error).message || l.failed);
      } finally {
        if (request === latest.current) setLoading(false);
      }
    },
    [actions, q, topic, month, pageSize],
  );

  useEffect(() => {
    void load(0);
  }, [load]);

  // The filters are extras: the list still works when they cannot be read.
  useEffect(() => {
    let live = true;
    actions.topics().then(
      (t) => live && setTopics(t),
      () => undefined,
    );
    return () => {
      live = false;
    };
  }, [actions]);

  useEffect(() => {
    let live = true;
    actions.months(topic).then(
      (m) => live && setMonths(m),
      () => undefined,
    );
    return () => {
      live = false;
    };
  }, [actions, topic]);

  const change = (next: StoryFilters) => {
    setFilters(next);
    onFilters?.(next);
  };

  const search = (e: FormEvent) => {
    e.preventDefault();
    change({ ...filters, q: text.trim() || undefined });
  };

  return (
    <section className="tsp-reader-archive">
      <form role="search" onSubmit={search} className="tsp-reader-search">
        <label htmlFor={searchId}>{l.search}</label>
        <input id={searchId} type="search" value={text} maxLength={200} onChange={(e) => setText(e.target.value)} />
        <button type="submit">{l.submit}</button>
      </form>
      {topics.length > 0 && (
        <div className="tsp-reader-filters" role="group" aria-label={l.topics}>
          <button type="button" aria-pressed={!topic} onClick={() => change({ ...filters, topic: undefined })}>
            {l.all}
          </button>
          {topics.map((t) => (
            <button
              key={t.topic}
              type="button"
              aria-pressed={topic === t.topic}
              onClick={() => change({ ...filters, topic: t.topic })}
            >
              {t.topic} ({t.count})
            </button>
          ))}
        </div>
      )}
      {(months.length > 0 || month) && (
        <p>
          <label htmlFor={monthId}>{l.month}</label>{" "}
          <select id={monthId} value={month ?? ""} onChange={(e) => change({ ...filters, month: e.target.value || undefined })}>
            <option value="">{l.anyMonth}</option>
            {month && !months.some((m) => m.month === month) && <option value={month}>{monthName(month, lang)}</option>}
            {months.map((m) => (
              <option key={m.month} value={m.month}>
                {monthName(m.month, lang)} ({m.count})
              </option>
            ))}
          </select>
        </p>
      )}
      {error && <p role="alert">{error}</p>}
      {!loading && !error && stories.length === 0 && <p>{l.empty}</p>}
      <StoryCards stories={stories} href={href} labels={l} />
      {stories.length < total && (
        <button type="button" disabled={loading} onClick={() => void load(stories.length)}>
          {l.more}
        </button>
      )}
    </section>
  );
}

export interface RelatedStoriesProps {
  slug: string;
  actions: Pick<StoryActions, "related">;
  href: (story: StorySummary) => string;
  limit?: number;
  labels?: Partial<StoryLabels>;
}

/** Stories sharing a topic with this one, to put under an article. Shows nothing when there are none. */
export function RelatedStories({ slug, actions, href, limit = 3, labels }: RelatedStoriesProps) {
  const l = { ...STORY_LABELS, ...labels };
  const [found, setFound] = useState<{ slug: string; stories: StorySummary[] }>({ slug, stories: [] });
  const titleId = useId();

  useEffect(() => {
    let live = true;
    actions.related(slug, limit).then(
      (stories) => live && setFound({ slug, stories }),
      () => undefined,
    );
    return () => {
      live = false;
    };
  }, [actions, slug, limit]);

  // Never show the last story's list under the next one.
  if (found.slug !== slug || found.stories.length === 0) return null;
  return (
    <section className="tsp-reader-related" aria-labelledby={titleId}>
      <h2 id={titleId}>{l.related}</h2>
      <StoryCards stories={found.stories} href={href} labels={l} />
    </section>
  );
}
