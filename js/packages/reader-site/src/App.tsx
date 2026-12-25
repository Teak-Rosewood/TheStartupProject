import {
  ArticlePage,
  type Article,
  type Correction,
  type Story,
  type StoryActions,
  type StoryFilters,
  type StorySummary,
  RelatedStories,
  StoryList,
} from "@tsp/reader";
import { useEffect, useMemo, useState } from "react";
import { Link, Route, Routes, useNavigate, useParams, useSearchParams } from "react-router-dom";

/** What the pages need from the API: `ReaderApi` in production, a fake in tests. */
export interface SiteApi extends StoryActions {
  story(slug: string, lang?: string): Promise<Story>;
  corrections(slug: string): Promise<Correction[]>;
}

/** The article component takes the shape the reader components draw; the API's story maps onto it. */
export function toArticle(s: Story): Article {
  return {
    title: s.title,
    summary: s.summary,
    lang: s.lang,
    body: s.body,
    disclosures: s.disclosures,
    publishedAt: s.published_at ?? undefined,
    updatedAt: s.updated_at,
  };
}

const href = (s: StorySummary) => `/stories/${encodeURIComponent(s.slug)}`;

function Archive({ api }: { api: SiteApi }) {
  const [params, setParams] = useSearchParams();
  const initial: StoryFilters = {
    q: params.get("q") ?? undefined,
    topic: params.get("topic") ?? undefined,
    month: params.get("month") ?? undefined,
  };
  return (
    <StoryList
      actions={api}
      href={href}
      initial={initial}
      onFilters={(f) => {
        const next = new URLSearchParams();
        for (const [k, v] of Object.entries(f)) if (v) next.set(k, String(v));
        setParams(next, { replace: true });
      }}
    />
  );
}

function StoryPage({ api }: { api: SiteApi }) {
  const { slug = "" } = useParams();
  const navigate = useNavigate();
  const [story, setStory] = useState<Story | null>(null);
  const [corrections, setCorrections] = useState<Correction[]>([]);
  const [error, setError] = useState(false);

  useEffect(() => {
    let current = true;
    setStory(null);
    setError(false);
    api.story(slug).then(
      (s) => current && setStory(s),
      () => current && setError(true),
    );
    // The corrections log is not served on every deployment; a missing log is an empty one.
    api.corrections(slug).then(
      (c) => current && setCorrections(c),
      () => current && setCorrections([]),
    );
    return () => {
      current = false;
    };
  }, [api, slug]);

  const article = useMemo(() => (story ? toArticle(story) : null), [story]);
  if (error) {
    return (
      <p role="alert">
        This story could not be found. <button onClick={() => navigate("/")}>Back to the stories</button>
      </p>
    );
  }
  if (!story || !article) return <p>Loading…</p>;
  return (
    <>
      <ArticlePage
        article={article}
        corrections={corrections}
        preview={story.preview ? <p className="site-preview">Subscribe to read the rest of this story.</p> : undefined}
      />
      <RelatedStories actions={api} slug={story.slug} href={href} />
    </>
  );
}

export function App({ api, title }: { api: SiteApi; title: string }) {
  return (
    <>
      <header className="site-header">
        <Link to="/">{title}</Link>
      </header>
      <main className="site-main">
        <Routes>
          <Route path="/" element={<Archive api={api} />} />
          <Route path="/stories/:slug" element={<StoryPage api={api} />} />
          <Route path="*" element={<p>Page not found. <Link to="/">Back to the stories</Link></p>} />
        </Routes>
      </main>
    </>
  );
}
