import { useRef, type ReactNode } from "react";
import { Blocks, type BlockRenderer } from "./Blocks.js";
import { formatDate, str } from "./format.js";
import { useReadingProgress } from "./progress.js";
import type { Article, Block, Correction, ReadingProgress } from "./types.js";

export const ARTICLE_LABELS = {
  published: "Published",
  updated: "Updated",
  about: "About this article",
  corrections: "Corrections and updates",
  disclosure: {
    ai_assistance: "AI assistance",
    methodology: "How we reported this",
    conflict: "Conflict of interest",
  } as Record<string, string>,
  kind: { correction: "Correction", clarification: "Clarification", update: "Update" } as Record<string, string>,
};
export type ArticleLabels = typeof ARTICLE_LABELS;

export interface ArticlePageProps {
  article: Article;
  /** The item's public corrections log (`ReaderApi.corrections`), newest first. */
  corrections?: Correction[];
  renderBlock?: BlockRenderer;
  /** Shown between the header and the body, e.g. the 'before' poll. */
  before?: ReactNode;
  /** Shown after the body and the corrections log, e.g. the 'after' poll and the takes. */
  children?: ReactNode;
  /**
   * Set when the reader got a paywalled preview: shown where the body stops (a sign-in or
   * subscribe prompt). A preview is never tracked, because it never counts as read.
   */
  preview?: ReactNode;
  /** Reading progress for the reading receipt; wire it to `ReaderApi.ping`. */
  onProgress?: (p: ReadingProgress) => void;
  progressIntervalMs?: number;
  labels?: Partial<ArticleLabels>;
}

/** A published article: title, summary, byline and dates, disclosures, the body and its corrections log. */
export function ArticlePage({
  article,
  corrections = [],
  renderBlock,
  before,
  children,
  preview,
  onProgress,
  progressIntervalMs,
  labels,
}: ArticlePageProps) {
  const l = { ...ARTICLE_LABELS, ...labels };
  const body = useRef<HTMLDivElement>(null);
  useReadingProgress(body, onProgress, {
    enabled: !!onProgress && !preview,
    intervalMs: progressIntervalMs,
    contentKey: article.title, // a router keeps this component for the next article
  });
  const disclosures = (article.disclosures ?? []).filter((d) => str(d.text));
  const updatedAt = article.updatedAt ?? corrections[0]?.at;

  return (
    <article className="tsp-reader-article" lang={article.lang}>
      <header>
        <h1>{article.title}</h1>
        {article.summary && <p className="tsp-reader-summary">{article.summary}</p>}
        <p className="tsp-reader-meta">
          {article.byline && <span className="tsp-reader-byline">{article.byline}</span>}
          {article.publishedAt && (
            <span>
              {l.published} <time dateTime={article.publishedAt}>{formatDate(article.publishedAt, article.lang)}</time>
            </span>
          )}
          {updatedAt && updatedAt !== article.publishedAt && (
            <span>
              {l.updated} <time dateTime={updatedAt}>{formatDate(updatedAt, article.lang)}</time>
            </span>
          )}
        </p>
      </header>
      {disclosures.length > 0 && <Disclosures blocks={disclosures} labels={l} />}
      {before}
      <div className="tsp-reader-body" ref={body}>
        <Blocks blocks={article.body} renderBlock={renderBlock} />
      </div>
      {preview && <div className="tsp-reader-preview">{preview}</div>}
      {corrections.length > 0 && <Corrections entries={corrections} lang={article.lang} labels={l} />}
      {children}
    </article>
  );
}

function Disclosures({ blocks, labels }: { blocks: Block[]; labels: ArticleLabels }) {
  return (
    <aside className="tsp-reader-disclosures" aria-label={labels.about}>
      {blocks.map((d, i) => (
        <p key={i} className={`tsp-reader-disclosure tsp-reader-disclosure-${str(d.type)}`}>
          {labels.disclosure[str(d.type)] && <strong>{labels.disclosure[str(d.type)]}: </strong>}
          {str(d.text)}
        </p>
      ))}
    </aside>
  );
}

export function Corrections({
  entries,
  lang,
  labels = ARTICLE_LABELS,
}: {
  entries: Correction[];
  lang?: string;
  labels?: ArticleLabels;
}) {
  return (
    <section className="tsp-reader-corrections" aria-label={labels.corrections}>
      <h2>{labels.corrections}</h2>
      <ul>
        {entries.map((c) => (
          <li key={c.id}>
            <strong>{labels.kind[c.kind] ?? c.kind}</strong>{" "}
            <time dateTime={c.at}>{formatDate(c.at, lang)}</time>: {c.note}
          </li>
        ))}
      </ul>
    </section>
  );
}
