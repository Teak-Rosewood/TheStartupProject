import { toApiError, type ApiClient, type ApiError, type operations, type Schemas } from "@tsp/api-client";

export type ItemSummary = Schemas["ItemSummary"];
export type ItemPage = Schemas["ItemPage"];
export type ItemDetail = Schemas["ItemDetail"];
export type ItemOut = Schemas["ItemOut"];
export type Version = Schemas["VersionOut"];
export type VersionDiff = Schemas["VersionDiff"];
export type Variant = Schemas["VariantOut"];
export type Translated = Schemas["TranslatedOut"];
export type Window = Schemas["WindowOut"];
export type WindowBody = Schemas["WindowBody"];
type ListParams = NonNullable<operations["list_items_api_cms_items_get"]["parameters"]["query"]>;
export type ItemState = NonNullable<ListParams["state"]>[number];
export type Block = Record<string, unknown> & { type?: string };

/** A check that stopped a publish, as the API reports it. */
export interface FailedCheck {
  check: string;
  details: Record<string, unknown>;
}

type Result = { data?: unknown; error?: unknown; response: Response };

/** Like `unwrap`, but keeps the list of failed checks a blocked publish (409) carries. */
async function call<T>(request: Promise<Result>): Promise<T> {
  const { data, error, response } = await request;
  if (response.ok) return data as T;
  const err: ApiError = toApiError(response, error);
  const raw = (error ?? {}) as { error?: { failed?: FailedCheck[] }; detail?: { failed?: FailedCheck[] } };
  const failed = raw.error?.failed ?? raw.detail?.failed;
  if (failed && err.details === undefined) err.details = { failed };
  throw err;
}

/** The checks that blocked a publish, from an error thrown by `CmsApi.publish`; empty otherwise. */
export function failedChecks(e: unknown): FailedCheck[] {
  const d = (e as ApiError | undefined)?.details as { failed?: FailedCheck[] } | undefined;
  return Array.isArray(d?.failed) ? d.failed : [];
}

/**
 * The editor API (`/api/cms`) for one organization, through the generated client. Every call sends
 * `X-Org-Id`, which the API needs when the signed-in person belongs to several organizations.
 */
export class CmsApi {
  constructor(private client: ApiClient, private orgId: string) {}

  private get header() {
    return { "x-org-id": this.orgId };
  }

  private item(itemId: string) {
    return { header: this.header, path: { item_id: itemId } };
  }

  /** `reviewDue` lists published stories whose review date has passed, the longest overdue first. */
  list(opts: { states?: ItemState[]; reviewDue?: boolean; limit?: number; offset?: number } = {}): Promise<ItemPage> {
    const query = { state: opts.states, review_due: opts.reviewDue, limit: opts.limit, offset: opts.offset };
    return call(this.client.GET("/api/cms/items", { params: { header: this.header, query } }));
  }

  get(itemId: string): Promise<ItemDetail> {
    return call(this.client.GET("/api/cms/items/{item_id}", { params: this.item(itemId) }));
  }

  version(itemId: string, versionId: string): Promise<Version> {
    return call(
      this.client.GET("/api/cms/items/{item_id}/versions/{version_id}", {
        params: { header: this.header, path: { item_id: itemId, version_id: versionId } },
      }),
    );
  }

  /** Replaces the story's topics. Readers see the change at once, without review. */
  setTopics(itemId: string, topics: string[]): Promise<ItemOut> {
    return call(this.client.PUT("/api/cms/items/{item_id}/topics", { params: this.item(itemId), body: { topics } }));
  }

  /** What changed from one version of the story to another; unchanged blocks are left out. */
  diff(itemId: string, fromVersion: string, toVersion: string): Promise<VersionDiff> {
    return call(
      this.client.GET("/api/cms/items/{item_id}/diff", {
        params: { ...this.item(itemId), query: { from_version: fromVersion, to_version: toVersion } },
      }),
    );
  }

  create(body: Schemas["ItemBody"]): Promise<ItemOut> {
    return call(this.client.POST("/api/cms/items", { params: { header: this.header }, body }));
  }

  save(itemId: string, body: Schemas["VersionBody"]): Promise<Schemas["VersionRef"]> {
    return call(this.client.POST("/api/cms/items/{item_id}/versions", { params: this.item(itemId), body }));
  }

  submit(itemId: string): Promise<ItemOut> {
    return call(this.client.POST("/api/cms/items/{item_id}/submit", { params: this.item(itemId) }));
  }

  approve(itemId: string): Promise<ItemOut> {
    return call(this.client.POST("/api/cms/items/{item_id}/approve", { params: this.item(itemId) }));
  }

  requestChanges(itemId: string, reason: string): Promise<ItemOut> {
    return call(
      this.client.POST("/api/cms/items/{item_id}/request-changes", { params: this.item(itemId), body: { reason } }),
    );
  }

  /** Publish later. `at` is an ISO time with its offset; a republish needs the correction fields. */
  schedule(itemId: string, at: string, correction?: Schemas["CorrectionBody"]): Promise<ItemOut> {
    return call(
      this.client.POST("/api/cms/items/{item_id}/schedule", {
        params: this.item(itemId),
        body: { at, ...(correction ?? {}) },
      }),
    );
  }

  /** A due review: keep the story `living` (a new cycle starts) or `frozen` (readers see why). */
  decideReview(itemId: string, decision: "living" | "frozen", reason = ""): Promise<ItemOut> {
    return call(
      this.client.POST("/api/cms/items/{item_id}/review", { params: this.item(itemId), body: { decision, reason } }),
    );
  }

  unfreeze(itemId: string, reason: string): Promise<ItemOut> {
    return call(this.client.POST("/api/cms/items/{item_id}/unfreeze", { params: this.item(itemId), body: { reason } }));
  }

  /** A correction, clarification or update note for readers, without a new version. */
  addNote(itemId: string, kind: string, publicNote: string): Promise<Schemas["NoteRef"]> {
    return call(
      this.client.POST("/api/cms/items/{item_id}/notes", {
        params: this.item(itemId),
        body: { kind, public_note: publicNote },
      }),
    );
  }

  unpublish(itemId: string, reason: string): Promise<ItemOut> {
    return call(this.client.POST("/api/cms/items/{item_id}/unpublish", { params: this.item(itemId), body: { reason } }));
  }

  /** Say the latest version in `lang` is ready to ship; saving a new one in `lang` makes it a draft again. */
  /** Drafts `lang` by machine-translating the primary language's latest version (editor role). */
  translate(itemId: string, lang: string): Promise<Translated> {
    return call(
      this.client.POST("/api/cms/items/{item_id}/variants/{lang}/translate", {
        params: { header: this.header, path: { item_id: itemId, lang } },
      }),
    );
  }

  markVariantReady(itemId: string, lang: string): Promise<Variant> {
    return call(
      this.client.POST("/api/cms/items/{item_id}/variants/{lang}/ready", {
        params: { header: this.header, path: { item_id: itemId, lang } },
      }),
    );
  }

  /** Take a scheduled story off the schedule; it is approved again. */
  unschedule(itemId: string): Promise<ItemOut> {
    return call(this.client.POST("/api/cms/items/{item_id}/unschedule", { params: this.item(itemId) }));
  }

  /** Restricted-mode windows (an election, a court case), the latest to start first. */
  windows(): Promise<Window[]> {
    return call(this.client.GET("/api/cms/windows", { params: { header: this.header } }));
  }

  /** Reviewers only. Times are ISO with an offset; the name must be new in the organization. */
  createWindow(body: WindowBody): Promise<Window> {
    return call(this.client.POST("/api/cms/windows", { params: { header: this.header }, body }));
  }

  /** Reviewers only. The window's rules stop applying at once. */
  async deleteWindow(name: string): Promise<void> {
    await call(this.client.DELETE("/api/cms/windows/{name}", { params: { header: this.header, path: { name } } }));
  }

  /** Throws with `failedChecks(e)` set when publishing is blocked. */
  publish(itemId: string, correction?: Schemas["CorrectionBody"]): Promise<ItemOut> {
    return call(
      this.client.POST("/api/cms/items/{item_id}/publish", { params: this.item(itemId), body: correction ?? null }),
    );
  }
}

/** Owners and admins review; every member edits (mirrors the API's principal). */
export const canReview = (role: string) => role === "owner" || role === "admin";
