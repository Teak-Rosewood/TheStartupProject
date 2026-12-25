import type { ReactNode } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "./client";
import { ComplaintPage, ComplaintsDesk, ComplaintsReport } from "./complaints";
import * as session from "./session";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

const complaint = (over: Record<string, unknown> = {}) => ({
  id: "c1", reference: "C-2026-0001", category: "accuracy", status: "received", level: 1, assigned_to: null,
  item_id: "i1", received_at: "2026-12-10T09:00:00Z", acknowledged_at: null, ack_due_at: "2020-01-01T00:00:00Z",
  resolve_due_at: "2099-01-01T00:00:00Z", closed_at: null, correction_id: null, ...over,
});
const detail = (over: Record<string, unknown> = {}) => ({
  ...complaint(), complainant_name: "Ravi", email: "ravi@example.com", message: "The vote was 6 to 3, not 7 to 2.",
  resolution: null, events: [{ at: "2026-12-10T09:00:00Z", actor: "complainant", kind: "received", note: "accuracy" }],
  ...over,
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

const at = (path: string, route: string, el: ReactNode) =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path={route} element={el} />
      </Routes>
    </MemoryRouter>,
  );

afterEach(() => vi.restoreAllMocks());

describe("complaints desk", () => {
  it("lists open complaints with their deadline and filters by status", async () => {
    const asked: string[] = [];
    withSession((req) => {
      const url = new URL(req.url);
      asked.push(url.search);
      return json(url.searchParams.get("status") === "resolved" ? [] : [complaint()]);
    });
    at("/orgs/o1/complaints", "/orgs/:orgId/complaints", <ComplaintsDesk />);
    const link = await screen.findByRole("link", { name: "C-2026-0001" });
    expect(link.getAttribute("href")).toBe("/orgs/o1/complaints/c1");
    expect(asked[0]).toContain("status=open");
    expect(screen.getByText(/Acknowledge by .* \(overdue\)/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Resolved" }));
    await screen.findByText("No complaints here.");
    expect(asked.at(-1)).toContain("status=resolved");
  });
});

describe("complaint page", () => {
  it("shows the message and history and acknowledges", async () => {
    let acked = false;
    const fetcher = withSession((req) => {
      if (req.method === "POST" && req.url.endsWith("/acknowledge")) {
        acked = true;
        return json(complaint({ status: "acknowledged", acknowledged_at: "2026-12-10T10:00:00Z" }));
      }
      return json(acked ? detail({ status: "acknowledged", acknowledged_at: "2026-12-10T10:00:00Z" }) : detail());
    });
    at("/orgs/o1/complaints/c1", "/orgs/:orgId/complaints/:complaintId", <ComplaintPage />);
    await screen.findByText("The vote was 6 to 3, not 7 to 2.");
    expect(screen.getByText(/Received by complainant/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Acknowledge" }));
    await screen.findByText("Acknowledged.");
    await screen.findByRole("button", { name: "Start work" });
    const post = fetcher.mock.calls.map(([r]) => r as Request).find((r) => r.method === "POST");
    expect(post?.headers.get("x-org-id")).toBe("o1");
  });

  it("resolves with a note for readers", async () => {
    const bodies: unknown[] = [];
    withSession(async (req) => {
      if (req.method === "POST") {
        bodies.push(await req.json());
        return json(complaint({ status: "resolved", closed_at: "2026-12-11T09:00:00Z" }));
      }
      return json(detail({ acknowledged_at: "2026-12-10T10:00:00Z", status: "in_progress" }));
    });
    at("/orgs/o1/complaints/c1", "/orgs/:orgId/complaints/:complaintId", <ComplaintPage />);
    fireEvent.change(await screen.findByLabelText("Outcome for the complainant"), { target: { value: "We fixed the count." } });
    fireEvent.click(screen.getByLabelText("Add a note for readers to the story"));
    fireEvent.click(screen.getByRole("button", { name: "Resolve" }));
    expect(await screen.findByRole("alert")).toHaveProperty("textContent", "Write the note readers see with the story.");
    fireEvent.change(screen.getByLabelText("Note for readers"), { target: { value: "The vote count was wrong." } });
    fireEvent.click(screen.getByRole("button", { name: "Resolve" }));
    await screen.findByText("Complaint resolved.");
    expect(bodies[0]).toEqual({
      resolution: "We fixed the count.",
      correction_kind: "correction",
      correction_note: "The vote count was wrong.",
    });
  });

  it("keeps a half-written note when the complaint is assigned", async () => {
    withSession((req) => (req.method === "POST" ? json(complaint({ assigned_to: "bo" })) : json(detail())));
    at("/orgs/o1/complaints/c1", "/orgs/:orgId/complaints/:complaintId", <ComplaintPage />);
    const note = (await screen.findByLabelText("Note or reason")) as HTMLTextAreaElement;
    fireEvent.change(note, { target: { value: "Spoke to the reporter" } });
    fireEvent.change(screen.getByLabelText("Assign to"), { target: { value: "bo" } });
    fireEvent.click(screen.getByRole("button", { name: "Assign" }));
    await screen.findByText(/Assigned to bo/);
    expect(note.value).toBe("Spoke to the reporter");
  });

  it("leaves resolving to reviewers", async () => {
    withSession(() => json(detail()), "member");
    at("/orgs/o1/complaints/c1", "/orgs/:orgId/complaints/:complaintId", <ComplaintPage />);
    await screen.findByText(/Only owners and admins/);
    expect(screen.queryByRole("button", { name: "Escalate" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Resolve" })).toBeNull();
  });
});

describe("complaints report", () => {
  it("shows the month's figures and downloads the CSV", async () => {
    const urls: string[] = [];
    withSession((req) => {
      urls.push(req.url);
      if (req.url.includes("report.csv")) return new Response("reference,category\n", { headers: { "content-type": "text/csv" } });
      return json({
        month: "2026-12", total: 3, by_category: { accuracy: 2, privacy: 1 }, by_status: { resolved: 3 }, escalated: 1,
        median_hours_to_acknowledge: 5, median_days_to_resolve: null,
      });
    });
    const create = vi.fn(() => "blob:x");
    const revoke = vi.fn();
    Object.assign(URL, { createObjectURL: create, revokeObjectURL: revoke });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    at("/orgs/o1/complaints/report", "/orgs/:orgId/complaints/report", <ComplaintsReport />);
    await screen.findByText("Accuracy: 2");
    expect(screen.getByText("5.0 hours")).toBeTruthy();
    expect(screen.getByText("No data")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Download CSV" }));
    await waitFor(() => expect(click).toHaveBeenCalled());
    expect(urls.some((u) => u.includes("report.csv?month="))).toBe(true);
    expect(revoke).toHaveBeenCalledWith("blob:x");
  });
});
