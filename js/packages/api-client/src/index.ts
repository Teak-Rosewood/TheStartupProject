import createClient, { type Client, type ClientOptions } from "openapi-fetch";
import type { components, operations, paths } from "./schema.js";

export type { components, operations, paths };
/** Named request and response bodies, e.g. `Schemas["ItemOut"]`. */
export type Schemas = components["schemas"];
export type ApiClient = Client<paths>;

export class ApiError extends Error {
  constructor(
    public status: number,
    public type: string,
    message: string,
    public details?: unknown,
    public requestId?: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export interface ApiClientOptions {
  /**
   * Origin the `/api/...` paths are relative to. Defaults to the page's own origin, so in a browser
   * served next to the API nothing needs setting; outside one (server rendering, scripts) pass it.
   */
  baseUrl?: string;
  /** Returns the current access token; sent as `Authorization: Bearer ...` when set. */
  token?: () => string | undefined | null | Promise<string | undefined | null>;
  /** Replaces the global fetch, for tests or server-side rendering. */
  fetch?: ClientOptions["fetch"];
  headers?: Record<string, string>;
}

/**
 * A typed client for every route of the sample API. Paths, parameters and bodies are checked
 * against the schema:
 *
 *     const api = createApiClient({ token: () => session.accessToken });
 *     const item = await unwrap(api.GET("/api/cms/items/{item_id}", { params: { path: { item_id } } }));
 */
export function createApiClient(options: ApiClientOptions = {}): ApiClient {
  const client = createClient<paths>({
    baseUrl: options.baseUrl ?? globalThis.location?.origin ?? "",
    fetch: options.fetch,
    headers: options.headers,
  });
  const token = options.token;
  if (token) {
    client.use({
      async onRequest({ request }) {
        const t = await token();
        if (t) request.headers.set("Authorization", `Bearer ${t}`);
        return request;
      },
    });
  }
  return client;
}

/** The API's error envelope is {error: {type, message, details, request_id}}; older routes use {detail}. */
export function toApiError(response: Response, body: unknown): ApiError {
  const b = (body ?? {}) as { error?: unknown; detail?: unknown };
  const e = b.error ?? b.detail;
  if (typeof e === "string") return new ApiError(response.status, "http_error", e);
  const o = (e ?? {}) as { type?: string; message?: string; details?: unknown; request_id?: string };
  return new ApiError(
    response.status,
    o.type ?? "http_error",
    o.message || response.statusText || `HTTP ${response.status}`,
    o.details,
    o.request_id ?? response.headers.get("x-request-id") ?? undefined,
  );
}

type Result = { data?: unknown; error?: unknown; response: Response };
/** The success body of a call; `void` for routes that answer 204 No Content. */
export type Data<R extends Result> = [NonNullable<R["data"]>] extends [never] ? void : NonNullable<R["data"]>;

/** Resolves to the response body, or throws ApiError for any non-2xx answer. */
export async function unwrap<R extends Result>(request: Promise<R>): Promise<Data<R>> {
  const { data, error, response } = await request;
  if (!response.ok) throw toApiError(response, error);
  return data as Data<R>;
}

export { readWebhookEvent, verifyWebhookSignature, type VerifyOptions, type WebhookEvent } from "./webhooks.js";
