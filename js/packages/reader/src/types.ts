import type { Schemas } from "@tsp/api-client";

/** A content block as the CMS stores it: `{type, ...}`. The shape is the product's own. */
export type Block = Record<string, unknown> & { type?: string };

/**
 * What the article page shows. It matches a published CMS version (`Schemas["VersionOut"]`), so a
 * product can pass one straight in; `byline` and `publishedAt` are the product's to fill.
 */
export interface Article {
  title: string;
  summary?: string;
  lang?: string;
  body: Block[];
  /** Disclosure blocks (`ai_assistance`, `methodology`, `conflict`) with a `text`. */
  disclosures?: Block[];
  byline?: string;
  /** ISO time. */
  publishedAt?: string;
  /** ISO time of the newest correction or update, shown next to the publish date. */
  updatedAt?: string;
}

export type Poll = Schemas["PollOut"];
export type PollPhase = "before" | "after";
export type PollAggregate = Schemas["PollAggregate"];
export type PollAnswerResult = Schemas["AnswerOut"];
export type PingResult = Schemas["PingOut"];
export type Eligibility = Schemas["EligibilityOut"];
export type Take = Schemas["PublicTake"];
export type TakePage = Schemas["PublicTakes"];
export type TakeReceipt = Schemas["SubmissionRef"];
export type Correction = Schemas["PublicCorrection"];

export type Story = Schemas["PublicStory"];
export type StorySummary = Schemas["PublicStorySummary"];
export type StoryPage = Schemas["PublicStoryPage"];
export type TopicCount = Schemas["TopicCount"];
export type MonthCount = Schemas["MonthCount"];

/** What a reader can narrow the story list by. */
export interface StoryFilters {
  /** Words to search for. */
  q?: string;
  topic?: string;
  /** As "2026-12". */
  month?: string;
}

/** What the story list and related stories need from the API; `ReaderApi` provides it. */
export interface StoryActions {
  stories(query?: StoryFilters & { limit?: number; offset?: number }): Promise<StoryPage>;
  topics(): Promise<TopicCount[]>;
  months(topic?: string): Promise<MonthCount[]>;
  related(slug: string, limit?: number): Promise<StorySummary[]>;
}

/** One end of a poll axis as `Polls.create` stores it. */
export interface Axis {
  label?: string;
  min: number;
  max: number;
  min_label?: string;
  max_label?: string;
  step?: number;
}

/** What a reader has done so far on the page, sent to `POST /api/engage/receipts/{item}/ping`. */
export interface ReadingProgress {
  /** Seconds the page was visible. */
  dwell: number;
  /** How far down the article the reader has scrolled, 0 to 1. */
  scroll: number;
  reachedEnd: boolean;
}

/** What the poll needs from the API; `ReaderApi` provides it, tests and stories can fake it. */
export interface PollActions {
  answer(pollId: string, phase: PollPhase, x: number, y?: number | null): Promise<PollAnswerResult>;
  aggregate(pollId: string): Promise<PollAggregate>;
}

/** What the takes section needs from the API. `eligibility` and `submitTake` need a signed-in reader. */
export interface TakeActions {
  takes(itemId: string, options?: { side?: string; limit?: number; offset?: number }): Promise<TakePage>;
  eligibility(itemId: string): Promise<Eligibility>;
  submitTake(itemId: string, side: string, body: string): Promise<TakeReceipt>;
}
