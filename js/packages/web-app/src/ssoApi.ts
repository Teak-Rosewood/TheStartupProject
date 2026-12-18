import { unwrap, type ApiClient, type Schemas } from "@tsp/api-client";

export type Connection = Schemas["SsoConnectionOut"];
export type Domain = Schemas["SsoDomainOut"];
export type ConnectionIn = Schemas["SsoConnectionIn"];

/** An organization's single sign-on (`/api/orgs/{id}/sso`): owners change it, admins read it. */
export class SsoApi {
  constructor(private client: ApiClient, private orgId: string) {}

  private get org() {
    return { path: { org_id: this.orgId } };
  }

  private domain(domain: string) {
    return { path: { org_id: this.orgId, domain } };
  }

  /** null until an owner saves a connection. */
  get(): Promise<Connection | null> {
    return unwrap(this.client.GET("/api/orgs/{org_id}/sso", { params: this.org }));
  }

  /** A new connection starts switched off. An OIDC client secret goes to the sign-in service only. */
  save(body: ConnectionIn): Promise<Connection> {
    return unwrap(this.client.PUT("/api/orgs/{org_id}/sso", { params: this.org, body }));
  }

  /** Requiring it needs it on and a verified domain. */
  switch(body: { enabled?: boolean; required?: boolean }): Promise<Connection> {
    return unwrap(this.client.PATCH("/api/orgs/{org_id}/sso", { params: this.org, body }));
  }

  remove(): Promise<void> {
    return unwrap(this.client.DELETE("/api/orgs/{org_id}/sso", { params: this.org }));
  }

  domains(): Promise<Domain[]> {
    return unwrap(this.client.GET("/api/orgs/{org_id}/sso/domains", { params: this.org }));
  }

  /** The answer names the DNS TXT record to add before verifying. */
  addDomain(domain: string): Promise<Domain> {
    return unwrap(this.client.POST("/api/orgs/{org_id}/sso/domains", { params: this.org, body: { domain } }));
  }

  verify(domain: string): Promise<Domain> {
    return unwrap(this.client.POST("/api/orgs/{org_id}/sso/domains/{domain}/verify", { params: this.domain(domain) }));
  }

  removeDomain(domain: string): Promise<void> {
    return unwrap(this.client.DELETE("/api/orgs/{org_id}/sso/domains/{domain}", { params: this.domain(domain) }));
  }
}

export type SsoRoute = Schemas["SsoRouteOut"];

/** Where an address signs in (`/api/public/sso/route`). Needs no sign-in; the API rate limits it. */
export function ssoRoute(client: ApiClient, email: string): Promise<SsoRoute> {
  return unwrap(client.GET("/api/public/sso/route", { params: { query: { email } } }));
}
