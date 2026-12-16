import { unwrap, type ApiClient, type operations, type Schemas } from "@tsp/api-client";

export type Complaint = Schemas["ComplaintOut"];
export type ComplaintDetail = Schemas["ComplaintDetail"];
export type ComplaintReport = Schemas["ComplaintReport"];
type ListQuery = NonNullable<operations["listing_api_cms_complaints_get"]["parameters"]["query"]>;
export type ComplaintFilter = NonNullable<ListQuery["status"]>;

export const COMPLAINT_STATUS_LABELS: Record<ComplaintFilter, string> = {
  open: "Open",
  received: "Received",
  acknowledged: "Acknowledged",
  in_progress: "In progress",
  escalated: "Escalated",
  resolved: "Resolved",
  rejected: "Rejected",
};

/** The complaints desk (`/api/cms/complaints`) for one organization, through the generated client. */
export class ComplaintsApi {
  constructor(private client: ApiClient, private orgId: string) {}

  private get header() {
    return { "x-org-id": this.orgId };
  }

  private one(id: string) {
    return { header: this.header, path: { complaint_id: id } };
  }

  list(status?: ComplaintFilter): Promise<Complaint[]> {
    return unwrap(this.client.GET("/api/cms/complaints", { params: { header: this.header, query: { status } } }));
  }

  get(id: string): Promise<ComplaintDetail> {
    return unwrap(this.client.GET("/api/cms/complaints/{complaint_id}", { params: this.one(id) }));
  }

  acknowledge(id: string, text?: string): Promise<Complaint> {
    return unwrap(
      this.client.POST("/api/cms/complaints/{complaint_id}/acknowledge", {
        params: this.one(id),
        body: text ? { text } : null,
      }),
    );
  }

  assign(id: string, assignee: string): Promise<Complaint> {
    return unwrap(this.client.POST("/api/cms/complaints/{complaint_id}/assign", { params: this.one(id), body: { assignee } }));
  }

  start(id: string): Promise<Complaint> {
    return unwrap(this.client.POST("/api/cms/complaints/{complaint_id}/start", { params: this.one(id) }));
  }

  note(id: string, text: string): Promise<Complaint> {
    return unwrap(this.client.POST("/api/cms/complaints/{complaint_id}/notes", { params: this.one(id), body: { text } }));
  }

  /** `correction` adds a note to the public corrections log of the story the complaint is about. */
  resolve(id: string, resolution: string, correction?: { kind: string; note: string }): Promise<Complaint> {
    const body = correction
      ? { resolution, correction_kind: correction.kind, correction_note: correction.note }
      : { resolution };
    return unwrap(this.client.POST("/api/cms/complaints/{complaint_id}/resolve", { params: this.one(id), body }));
  }

  reject(id: string, text: string): Promise<Complaint> {
    return unwrap(this.client.POST("/api/cms/complaints/{complaint_id}/reject", { params: this.one(id), body: { text } }));
  }

  escalate(id: string, text: string): Promise<Complaint> {
    return unwrap(this.client.POST("/api/cms/complaints/{complaint_id}/escalate", { params: this.one(id), body: { text } }));
  }

  report(month: string): Promise<ComplaintReport> {
    return unwrap(this.client.GET("/api/cms/complaints/report", { params: { header: this.header, query: { month } } }));
  }

  reportCsv(month: string): Promise<string> {
    return unwrap(
      this.client.GET("/api/cms/complaints/report.csv", {
        params: { header: this.header, query: { month } },
        parseAs: "text",
      }),
    ) as Promise<string>;
  }
}
