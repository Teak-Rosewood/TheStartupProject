import { unwrap, type ApiClient } from "@tsp/api-client";
import type {
  Correction,
  Eligibility,
  PingResult,
  Poll,
  PollActions,
  PollAggregate,
  PollAnswerResult,
  PollPhase,
  MonthCount,
  ReadingProgress,
  Story,
  StoryActions,
  StoryFilters,
  StoryPage,
  StorySummary,
  TopicCount,
  TakeActions,
  TakePage,
  TakeReceipt,
} from "./types.js";

/**
 * The reader-facing API through the generated client, for one publishing organization. `orgId` is
 * the publisher (a namespace on the engage routes, not a permission). Polls, pings and submitting
 * take a signed-in client; reading takes and corrections does not.
 */
export class ReaderApi implements PollActions, TakeActions, StoryActions {
  constructor(
    private client: ApiClient,
    private orgId: string,
  ) {}

  // openapi-fetch widens the `shift` tuple to an array, so these two say the schema's exact type.
  async polls(itemId: string): Promise<Poll[]> {
    return <Promise<Poll[]>>unwrap(this.client.GET("/api/engage/polls", { params: { query: { org_id: this.orgId, item_id: itemId } } }));
  }

  async answer(pollId: string, phase: PollPhase, x: number, y?: number | null): Promise<PollAnswerResult> {
    return <Promise<PollAnswerResult>>unwrap(
      this.client.POST("/api/engage/polls/{poll_id}/answers", {
        params: { path: { poll_id: pollId } },
        body: { phase, x, y: y ?? null },
      }),
    );
  }

  async aggregate(pollId: string): Promise<PollAggregate> {
    return unwrap(this.client.GET("/api/engage/polls/{poll_id}/aggregate", { params: { path: { poll_id: pollId } } }));
  }

  /** Reading progress. 404 means the server never served this reader the full item (no receipt). */
  async ping(itemId: string, p: ReadingProgress): Promise<PingResult> {
    return unwrap(
      this.client.POST("/api/engage/receipts/{item_id}/ping", {
        params: { path: { item_id: itemId } },
        body: {
          org_id: this.orgId,
          dwell: Math.max(0, Math.round(p.dwell)),
          scroll: Math.min(1, Math.max(0, p.scroll)),
          reached_end: p.reachedEnd,
        },
      }),
    );
  }

  async takes(itemId: string, options: { side?: string; limit?: number; offset?: number } = {}): Promise<TakePage> {
    return unwrap(
      this.client.GET("/api/engage/public/items/{item_id}/submissions", {
        params: {
          path: { item_id: itemId },
          query: { org_id: this.orgId, side: options.side, limit: options.limit, offset: options.offset },
        },
      }),
    );
  }

  async eligibility(itemId: string): Promise<Eligibility> {
    return unwrap(
      this.client.GET("/api/engage/items/{item_id}/eligibility", {
        params: { path: { item_id: itemId }, query: { org_id: this.orgId } },
      }),
    );
  }

  async submitTake(itemId: string, side: string, body: string): Promise<TakeReceipt> {
    return unwrap(
      this.client.PUT("/api/engage/items/{item_id}/submission", {
        params: { path: { item_id: itemId } },
        body: { org_id: this.orgId, side, body },
      }),
    );
  }

  // The story routes are served only when the API sets `CMS_PUBLIC_ORG`, which also names the publisher.

  /** Published stories, newest first. */
  async stories(query: StoryFilters & { type?: string[]; limit?: number; offset?: number } = {}): Promise<StoryPage> {
    const { q, topic, month, type, limit, offset } = query;
    return unwrap(
      this.client.GET("/api/public/cms/stories", {
        params: { query: { q, topic: topic ? [topic] : undefined, month, type, limit, offset } },
      }),
    );
  }

  /** One published story. With a paywall, `preview` says the body is only its first blocks. */
  async story(slug: string, lang?: string): Promise<Story> {
    return unwrap(this.client.GET("/api/public/cms/stories/{slug}", { params: { path: { slug }, query: { lang } } }));
  }

  async topics(): Promise<TopicCount[]> {
    const out = await unwrap(this.client.GET("/api/public/cms/topics"));
    return out.topics;
  }

  async months(topic?: string): Promise<MonthCount[]> {
    const out = await unwrap(
      this.client.GET("/api/public/cms/months", { params: { query: { topic: topic ? [topic] : undefined } } }),
    );
    return out.months;
  }

  async related(slug: string, limit?: number): Promise<StorySummary[]> {
    const out = await unwrap(
      this.client.GET("/api/public/cms/stories/{slug}/related", { params: { path: { slug }, query: { limit } } }),
    );
    return out.stories;
  }

  /** The item's public corrections and updates log (served only when the API sets `CMS_PUBLIC_ORG`). */
  async corrections(slug: string): Promise<Correction[]> {
    const log = await unwrap(this.client.GET("/api/public/cms/items/{slug}/corrections", { params: { path: { slug } } }));
    return log.corrections;
  }
}

/**
 * An `onProgress` for `ArticlePage` that sends pings and never throws: a 404 (the reader was not
 * served the full item) or a 429 (too many pings) just drops that ping. `onResult` sees each
 * answer, e.g. to check takes eligibility again once `read` turns true.
 */
export function readingReporter(
  api: Pick<ReaderApi, "ping">,
  itemId: string,
  onResult?: (r: PingResult) => void,
): (p: ReadingProgress) => void {
  return (p) => {
    api.ping(itemId, p).then(
      (r) => onResult?.(r),
      () => undefined,
    );
  };
}
