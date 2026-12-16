import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "./client";
import { checkFile, Files, formatBytes, type StoredFile } from "./files";
import * as session from "./session";

const json = (body: unknown, status = 200) =>
  new Response(status === 204 ? null : JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });

function withSession(role: string, handler: (req: Request) => Response | Promise<Response>) {
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) =>
    handler(input instanceof Request ? input : new Request(input, init)),
  );
  vi.spyOn(session, "useSession").mockReturnValue({
    cfg: {} as never, api: {} as never, client: apiClient(() => "tok", fetcher as typeof fetch),
    reload: async () => {}, signOut: async () => {},
    me: { sub: "me", email: "a@b.c", name: null, organizations: [{ id: "o1", name: "Acme", slug: "acme", role }] },
  });
}

const MB = 1024 * 1024;
const listing = (files: StoredFile[] = [], used = 3 * MB) => ({
  files, used_bytes: used, quota_bytes: 1024 * MB, max_bytes: 10 * MB, allowed_types: ["application/pdf", "image/png"],
});
const report = { id: "f1", filename: "report.pdf", content_type: "application/pdf", size: 2 * MB, created_at: "2026-12-10T09:00:00Z" };

const page = (open?: (url: string) => void) =>
  render(
    <MemoryRouter initialEntries={["/orgs/o1/files"]}>
      <Routes>
        <Route path="/orgs/:orgId/files" element={<Files open={open} />} />
      </Routes>
    </MemoryRouter>,
  );

const choose = (name: string, type: string, size = 100) => {
  const f = new File([new Uint8Array(size)], name, { type });
  fireEvent.change(screen.getByLabelText("File to upload"), { target: { files: [f] } });
  return f;
};

afterEach(() => vi.restoreAllMocks());

describe("files", () => {
  it("formats sizes and checks a file before asking the API", () => {
    expect(formatBytes(1)).toBe("1 byte");
    expect(formatBytes(512)).toBe("512 bytes");
    expect(formatBytes(3482)).toBe("3.4 KB");
    expect(formatBytes(12 * MB)).toBe("12 MB");
    expect(formatBytes(1024 * MB)).toBe("1 GB");
    const l = listing([], 1020 * MB);
    expect(checkFile({ size: 10, type: "text/html" }, l)).toBe("That type of file isn't accepted here.");
    expect(checkFile({ size: 0, type: "image/png" }, l)).toBe("That file is empty.");
    expect(checkFile({ size: 11 * MB, type: "image/png" }, l)).toBe("Files can be up to 10 MB.");
    expect(checkFile({ size: 5 * MB, type: "image/png" }, l)).toMatch(/isn't enough storage left/);
    expect(checkFile({ size: 1 * MB, type: "image/png" }, l)).toBeNull();
  });

  it("lists files with the storage used and downloads one", async () => {
    withSession("member", (req) => {
      const p = new URL(req.url).pathname;
      if (p.endsWith("/download")) return json({ url: "https://bucket.example/report.pdf?sig=1" });
      return json(listing([report]));
    });
    const opened: string[] = [];
    page((u) => opened.push(u));
    expect(await screen.findByText("3 MB of 1 GB used.")).toBeTruthy();
    expect(screen.getByText(/report\.pdf \(2 MB,/)).toBeTruthy();
    expect(screen.queryByText("Delete")).toBeNull(); // members can't delete
    fireEvent.click(screen.getByText("Download"));
    await waitFor(() => expect(opened).toEqual(["https://bucket.example/report.pdf?sig=1"]));
  });

  it("uploads a file straight to storage and has the API check it", async () => {
    const calls: string[] = [];
    let files: StoredFile[] = [];
    withSession("member", async (req) => {
      const p = new URL(req.url).pathname;
      calls.push(`${req.method} ${p}`);
      if (req.method === "POST" && p === "/api/orgs/o1/files") {
        expect(await req.json()).toEqual({ filename: "deck.pdf", content_type: "application/pdf", size: 100 });
        return json({ file_id: "f9", upload: { url: "https://bucket.example/", fields: { key: "uploads/o1/x/deck.pdf", policy: "p" } } }, 201);
      }
      if (p.endsWith("/complete")) {
        files = [{ ...report, id: "f9", filename: "deck.pdf", size: 100 }];
        return json({ file_id: "f9", status: "ready", size: 100 });
      }
      return json(listing(files));
    });
    const posted: { url: string; keys: string[] }[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (url, init) => {
      const form = init?.body as FormData;
      posted.push({ url: String(url), keys: [...form.keys()] });
      return new Response(null, { status: 204 });
    });
    page();
    await screen.findByText("No files yet.");
    choose("deck.pdf", "application/pdf");
    fireEvent.click(screen.getByText("Upload"));
    expect((await screen.findByRole("status")).textContent).toBe("deck.pdf is uploaded.");
    expect(posted).toEqual([{ url: "https://bucket.example/", keys: ["key", "policy", "file"] }]);
    expect(calls).toContain("POST /api/orgs/o1/files/f9/complete");
    expect(await screen.findByText(/deck\.pdf \(100 bytes,/)).toBeTruthy();
  });

  it("refuses a file the server won't take without asking it", async () => {
    let posts = 0;
    withSession("member", (req) => {
      if (req.method === "POST") posts += 1;
      return json(listing());
    });
    page();
    await screen.findByText("No files yet.");
    choose("page.html", "text/html");
    fireEvent.click(screen.getByText("Upload"));
    expect((await screen.findByRole("alert")).textContent).toBe("That type of file isn't accepted here.");
    expect(posts).toBe(0);
  });

  it("keeps an upload the scanner couldn't check yet and checks it again", async () => {
    let completes = 0;
    withSession("member", (req) => {
      const p = new URL(req.url).pathname;
      if (req.method === "POST" && p === "/api/orgs/o1/files")
        return json({ file_id: "f9", upload: { url: "https://bucket.example/", fields: {} } }, 201);
      if (p.endsWith("/complete")) {
        completes += 1;
        return completes === 1
          ? json({ error: { type: "scan_unavailable", message: "the file could not be checked yet; try again shortly" } }, 503)
          : json({ file_id: "f9", status: "ready", size: 100 });
      }
      return json(listing());
    });
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(null, { status: 204 }));
    page();
    await screen.findByText("No files yet.");
    choose("scan.png", "image/png");
    fireEvent.click(screen.getByText("Upload"));
    expect((await screen.findByRole("status")).textContent).toMatch(/scan\.png arrived, but it couldn't be checked yet/);
    fireEvent.click(screen.getByText("Check scan.png again"));
    await waitFor(() => expect(screen.getByRole("status").textContent).toBe("scan.png is uploaded."));
    expect(screen.queryByText("Check scan.png again")).toBeNull();
  });

  it("lets admins delete a file after confirming", async () => {
    let files = [report];
    const deleted: string[] = [];
    withSession("admin", (req) => {
      const p = new URL(req.url).pathname;
      if (req.method === "DELETE") {
        deleted.push(p);
        files = [];
        return json(null, 204);
      }
      return json(listing(files));
    });
    const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
    page();
    fireEvent.click(await screen.findByText("Delete"));
    expect(deleted).toEqual([]);
    fireEvent.click(screen.getByText("Delete"));
    expect((await screen.findByRole("status")).textContent).toBe("report.pdf is deleted.");
    expect(deleted).toEqual(["/api/orgs/o1/files/f1"]);
    expect(confirm).toHaveBeenCalledWith("Delete report.pdf? This can't be undone.");
    expect(await screen.findByText("No files yet.")).toBeTruthy();
  });
});
