import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "./client";
import * as session from "./session";
import { SingleSignOn } from "./sso";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

const conn = (over: Record<string, unknown> = {}) => ({
  provider: "sso-o1", protocol: "saml", settings: { metadata_url: "https://idp.acme.test/m.xml" },
  default_role: "member", enabled: false, required: false, ...over,
});
const domain = (over: Record<string, unknown> = {}) => ({
  domain: "acme.test", record_name: "_tsp-sso.acme.test", record_value: "tsp-sso=abc", verified_at: null, ...over,
});

type Handler = (req: Request) => Response | Promise<Response>;
function withSession(handler: Handler, role = "owner") {
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) =>
    handler(input instanceof Request ? input : new Request(input, init)),
  );
  vi.spyOn(session, "useSession").mockReturnValue({
    cfg: {} as never, api: {} as never, client: apiClient(() => "tok", fetcher as typeof fetch),
    reload: async () => {}, signOut: async () => {},
    me: { sub: "s", email: "a@b.c", name: null, organizations: [{ id: "o1", name: "Acme", slug: "acme", role }] },
  });
  return fetcher;
}

/** A small in-memory server for the page's calls, recording what was sent. */
function server(state: { conn: unknown; domains: unknown[] }) {
  const sent: { method: string; path: string; body: unknown }[] = [];
  const handler: Handler = async (req) => {
    const path = new URL(req.url).pathname;
    const body = req.method === "GET" || req.method === "DELETE" ? null : await req.json().catch(() => null);
    if (req.method !== "GET") sent.push({ method: req.method, path, body });
    if (path.endsWith("/sso") && req.method === "GET") return json(state.conn);
    if (path.endsWith("/sso/domains") && req.method === "GET") return json(state.domains);
    if (path.endsWith("/sso") && req.method === "PUT") return json((state.conn = conn(body as Record<string, unknown>)));
    if (path.endsWith("/sso") && req.method === "PATCH")
      return json((state.conn = { ...(state.conn as object), ...(body as object) }));
    if (path.endsWith("/sso/domains") && req.method === "POST") {
      const d = domain({ domain: (body as { domain: string }).domain });
      state.domains = [d];
      return json(d, 201);
    }
    if (path.endsWith("/verify")) return json({ error: { type: "invalid_sso", message: "no TXT record found" } }, 400);
    return json({}, 404);
  };
  return { sent, handler };
}

const show = () =>
  render(
    <MemoryRouter initialEntries={["/orgs/o1/sso"]}>
      <Routes>
        <Route path="/orgs/:orgId/sso" element={<SingleSignOn />} />
      </Routes>
    </MemoryRouter>,
  );

afterEach(() => vi.restoreAllMocks());

describe("single sign-on", () => {
  it("is only for owners and admins", () => {
    withSession(server({ conn: null, domains: [] }).handler, "member");
    show();
    expect(screen.getByText(/Only owners and admins of Acme/)).toBeTruthy();
  });

  it("lets an owner give SAML metadata as a file", async () => {
    const s = server({ conn: null, domains: [] });
    withSession(s.handler);
    show();
    fireEvent.change(await screen.findByLabelText("Metadata from"), { target: { value: "file" } });
    const xml = '<EntityDescriptor entityID="https://idp.acme.test"/>';
    fireEvent.change(screen.getByLabelText("Metadata file"), {
      target: { files: [new File([xml], "metadata.xml", { type: "text/xml" })] },
    });
    await waitFor(() => expect((screen.getByLabelText("Metadata XML") as HTMLTextAreaElement).value).toBe(xml));
    fireEvent.click(screen.getByRole("button", { name: "Set up" }));
    await waitFor(() => expect(s.sent[0]?.method).toBe("PUT"));
    expect(s.sent[0].body).toMatchObject({ protocol: "saml", settings: { metadata_xml: xml } });
  });

  it("lets an owner set up OIDC, add a domain and see why verifying failed", async () => {
    const s = server({ conn: null, domains: [] });
    withSession(s.handler);
    show();
    fireEvent.change(await screen.findByLabelText("Protocol"), { target: { value: "oidc" } });
    fireEvent.change(screen.getByLabelText("Issuer"), { target: { value: "https://id.acme.test" } });
    fireEvent.change(screen.getByLabelText("Client ID"), { target: { value: "client-1" } });
    fireEvent.change(screen.getByLabelText("Client secret"), { target: { value: "shh" } });
    fireEvent.click(screen.getByRole("button", { name: "Set up" }));
    await waitFor(() => expect(s.sent[0]?.method).toBe("PUT"));
    expect(s.sent[0].body).toEqual({
      protocol: "oidc",
      settings: { issuer: "https://id.acme.test", client_id: "client-1" },
      default_role: "member",
      client_secret: "shh",
    });
    expect(await screen.findByText(/Off\./)).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Domain"), { target: { value: "acme.test" } });
    fireEvent.click(screen.getByRole("button", { name: "Add domain" }));
    expect(await screen.findByText("_tsp-sso.acme.test")).toBeTruthy();
    expect(screen.getByText("tsp-sso=abc")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Verify" }));
    expect(await screen.findByText(/no TXT record found/)).toBeTruthy();
  });

  it("only lets an owner require it once a domain is verified", async () => {
    const s = server({ conn: conn({ enabled: true }), domains: [domain()] });
    withSession(s.handler);
    show();
    const require = await screen.findByRole("button", { name: "Require it" });
    expect((require as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(/sign in through your identity provider once yourself/)).toBeTruthy();
  });

  it("switches on and requires it with a verified domain", async () => {
    const s = server({ conn: conn(), domains: [domain({ verified_at: "2026-12-18T09:00:00Z" })] });
    withSession(s.handler);
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Switch on" }));
    fireEvent.click(await screen.findByRole("button", { name: "Require it" }));
    expect(await screen.findByText(/required for your domains/)).toBeTruthy();
    expect(s.sent.map((x) => x.body)).toEqual([{ enabled: true }, { required: true }]);
  });

  it("shows admins the setup without changing it", async () => {
    withSession(server({ conn: conn({ enabled: true }), domains: [domain()] }).handler, "admin");
    show();
    expect(await screen.findByText("SAML, set up")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Switch off" })).toBeNull();
    expect(screen.queryByRole("form", { name: "New domain" })).toBeNull();
  });
});

describe("details for the identity provider", () => {
  it("builds the addresses from the hosted login and the user pool", async () => {
    const { providerDetails } = await import("./sso");
    expect(
      providerDetails(
        "https://login.example.com/",
        "https://cognito-idp.ap-south-1.amazonaws.com/ap-south-1_abc",
      ),
    ).toEqual({
      samlAcsUrl: "https://login.example.com/saml2/idpresponse",
      samlEntityId: "urn:amazon:cognito:sp:ap-south-1_abc",
      oidcRedirectUri: "https://login.example.com/oauth2/idpresponse",
    });
  });
});
