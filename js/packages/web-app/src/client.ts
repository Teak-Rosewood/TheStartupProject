import { createApiClient, type ApiClient } from "@tsp/api-client";

export { ApiError as ClientError, unwrap, type Schemas } from "@tsp/api-client";

/**
 * The generated, schema-checked client (js/packages/api-client) for screens that call the API.
 * Same origin: CloudFront serves the app under /app and the API under /api.
 */
export function apiClient(
  token: () => string | undefined | Promise<string | undefined>,
  fetcher?: typeof fetch,
): ApiClient {
  return createApiClient({ token, fetch: fetcher });
}
