import { unwrap, type ApiClient, type Schemas } from "@tsp/api-client";

export type Endpoint = Schemas["EndpointOut"];
export type NewEndpoint = Schemas["EndpointCreated"];
export type Delivery = Schemas["DeliveryOut"];

/** An organization's webhook endpoints and deliveries (`/api/orgs/{id}/webhooks`), for its admins. */
export interface DeliveryFilter {
  endpointId?: string;
  status?: string;
  before?: string;
}

export class WebhooksApi {
  constructor(private client: ApiClient, private orgId: string) {}

  private get org() {
    return { path: { org_id: this.orgId } };
  }

  private endpoint(id: string) {
    return { path: { org_id: this.orgId, endpoint_id: id } };
  }

  /** Event names endpoints may subscribe to (`webhook.test` included); null means any. */
  async events(): Promise<string[] | null> {
    return (await unwrap(this.client.GET("/api/orgs/{org_id}/webhooks/events", { params: this.org }))).events;
  }

  list(): Promise<Endpoint[]> {
    return unwrap(this.client.GET("/api/orgs/{org_id}/webhooks", { params: this.org }));
  }

  /** The answer carries the signing secret, which is never shown again. */
  add(url: string, events: string[], description = ""): Promise<NewEndpoint> {
    return unwrap(this.client.POST("/api/orgs/{org_id}/webhooks", { params: this.org, body: { url, events, description } }));
  }

  remove(id: string): Promise<void> {
    return unwrap(this.client.DELETE("/api/orgs/{org_id}/webhooks/{endpoint_id}", { params: this.endpoint(id) }));
  }

  /** A new secret; the old one keeps signing for 24 hours. */
  async rotate(id: string): Promise<string> {
    return (await unwrap(this.client.POST("/api/orgs/{org_id}/webhooks/{endpoint_id}/rotate", { params: this.endpoint(id) }))).secret;
  }

  /** Turn an endpoint off (no new events) or back on (its failure count starts again). */
  setEnabled(id: string, enabled: boolean): Promise<Endpoint> {
    return enabled
      ? unwrap(this.client.POST("/api/orgs/{org_id}/webhooks/{endpoint_id}/enable", { params: this.endpoint(id) }))
      : unwrap(this.client.POST("/api/orgs/{org_id}/webhooks/{endpoint_id}/disable", { params: this.endpoint(id) }));
  }

  async test(id: string): Promise<string> {
    return (await unwrap(this.client.POST("/api/orgs/{org_id}/webhooks/{endpoint_id}/test", { params: this.endpoint(id) })))
      .delivery_id;
  }

  /** Newest first; pass the last id you got as `before` for the page after it. */
  deliveries(filter: DeliveryFilter = {}, limit = 50): Promise<Delivery[]> {
    const query = {
      limit,
      endpoint_id: filter.endpointId || undefined,
      status: filter.status || undefined,
      before: filter.before || undefined,
    };
    return unwrap(this.client.GET("/api/orgs/{org_id}/webhook-deliveries", { params: { ...this.org, query } }));
  }

  /** Send a failed delivery again, with the same event id. */
  async resend(deliveryId: string): Promise<string> {
    return (
      await unwrap(
        this.client.POST("/api/orgs/{org_id}/webhook-deliveries/{delivery_id}/resend", {
          params: { path: { org_id: this.orgId, delivery_id: deliveryId } },
        }),
      )
    ).delivery_id;
  }
}
