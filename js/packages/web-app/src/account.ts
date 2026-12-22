import { unwrap, type ApiClient, type Schemas } from "@tsp/api-client";

export type Me = Schemas["MeOut"];
export type OrgSummary = Schemas["OrgOut"];
export type Plan = Schemas["PlanOut"];
export type Billing = Schemas["BillingOut"];
export type Checkout = Schemas["CheckoutOut"];
export type Invoice = Schemas["InvoiceOut"];
export type ApiKey = Schemas["ApiKeyOut"];
export type ConsentStatus = Schemas["ConsentStatusOut"];
export type BillingProfile = Schemas["BillingProfile"];
export type BillingProfileIn = Schemas["tsp__payments__api__ProfileIn"];

/**
 * The account, billing and settings calls the web app makes, over the generated client, so every
 * path, body and answer is checked against the API's schema.
 */
export function accountApi(client: ApiClient) {
  const org = (org_id: string) => ({ params: { path: { org_id } } });
  return {
    me: () => unwrap(client.GET("/api/me")),
    /** The interface language, kept with the person so it follows them to other devices. */
    setLanguage: (language: string) => unwrap(client.PUT("/api/me/language", { body: { language } })),
    createOrg: (name: string) => unwrap(client.POST("/api/orgs", { body: { name } })),

    plans: () => unwrap(client.GET("/api/billing/plans")),
    billing: (orgId: string) => unwrap(client.GET("/api/orgs/{org_id}/billing", org(orgId))),
    checkout: (orgId: string, plan_code: string) =>
      unwrap(client.POST("/api/orgs/{org_id}/billing/checkout", { ...org(orgId), body: { plan_code } })),
    confirm: (orgId: string, body: Schemas["ConfirmIn"]) =>
      unwrap(client.POST("/api/orgs/{org_id}/billing/confirm", { ...org(orgId), body })),
    cancelSubscription: (orgId: string) =>
      unwrap(client.POST("/api/orgs/{org_id}/billing/cancel", { ...org(orgId), body: {} })),
    /** The organization's billing details for GST invoices, or null before any are saved. Owners and admins. */
    billingProfile: async (orgId: string): Promise<BillingProfile | null> =>
      (await unwrap(client.GET("/api/orgs/{org_id}/billing/profile", org(orgId)))) ?? null,
    saveBillingProfile: (orgId: string, body: BillingProfileIn) =>
      unwrap(client.PUT("/api/orgs/{org_id}/billing/profile", { ...org(orgId), body })),

    invoices: (orgId: string) => unwrap(client.GET("/api/orgs/{org_id}/invoices", org(orgId))),
    /** A short-lived signed link to the invoice PDF, or null while the PDF is not ready yet. */
    invoicePdfUrl: async (orgId: string, invoice_id: string) =>
      (
        await unwrap(
          client.GET("/api/orgs/{org_id}/invoices/{invoice_id}/pdf", { params: { path: { org_id: orgId, invoice_id } } }),
        )
      ).url,

    apiKeys: (orgId: string) => unwrap(client.GET("/api/orgs/{org_id}/api-keys", org(orgId))),
    createKey: (orgId: string, name: string, scopes: string[]) =>
      unwrap(client.POST("/api/orgs/{org_id}/api-keys", { ...org(orgId), body: { name, scopes } })),
    revokeKey: (orgId: string, key_id: string) =>
      unwrap(client.DELETE("/api/orgs/{org_id}/api-keys/{key_id}", { params: { path: { org_id: orgId, key_id } } })),

    consents: () => unwrap(client.GET("/api/me/consents")),
    acceptConsents: (documents: Record<string, string>) =>
      unwrap(client.POST("/api/me/consents", { body: { documents } })),
    requestExport: () => unwrap(client.POST("/api/me/export")),
    requestDelete: () => unwrap(client.POST("/api/me/delete")),
    deletionStatus: () => unwrap(client.GET("/api/me/delete")),
    cancelDelete: () => unwrap(client.POST("/api/me/delete/cancel")),

    referral: () => unwrap(client.GET("/api/me/referral")),

    emailPrefs: () => unwrap(client.GET("/api/me/email-preferences")),
    setMarketing: (marketing: boolean) => unwrap(client.PUT("/api/me/email-preferences", { body: { marketing } })),
  };
}

export type AccountApi = ReturnType<typeof accountApi>;
