import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "./client";
import { StoryEditor } from "./editor";
import * as session from "./session";
import { ReviewStory } from "./stories";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

const item = (over: Record<string, unknown> = {}) => ({
  id: "i1", type: "article", slug: "budget-vote", state: "draft", lang: "en",
  current_version_id: "v1", published_version_id: null, publish_at: null, lifecycle: "open",
  review_due_at: null, frozen_at: null, frozen_reason: null,
  versions: [
    { id: "v1", number: 1, lang: "en", title: "Council passes the budget", author_kind: "human" },
    { id: "v2", number: 2, lang: "hi", title: "परिषद ने बजट पास किया", author_kind: "human" },
  ],
  variants: [
    { lang: "en", state: "ready", version_id: "v1" },
    { lang: "hi", state: "draft", version_id: "v2" },
  ],
  ...over,
});
const version = (id: string, lang: string, title: string, text: string) => ({
  id, number: id === "v1" ? 1 : 2, lang, title, author_kind: "human", body: [{ type: "paragraph", text }],
  summary: "", disclosures: [], change_note: "", created_by: "ann", created_at: "2026-12-10T09:00:00Z",
});
const versions: Record<string, unknown> = {
  v1: version("v1", "en", "Council passes the budget", "It passed 7 to 2."),
  v2: version("v2", "hi", "परिषद ने बजट पास किया", "यह 7 से 2 से पास हुआ।"),
};

/** The review screen also loads the story's reader polls; these tests have none. */
const readerPolls =
  (handler: (req: Request) => Response | Promise<Response>) =>
  (req: Request) =>
    new URL(req.url).pathname === "/api/engage/polls" ? json([]) : handler(req);

function withSession(handler: (req: Request) => Response | Promise<Response>, role = "member") {
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) =>
    readerPolls(handler)(input instanceof Request ? input : new Request(input, init)),
  );
  vi.spyOn(session, "useSession").mockReturnValue({
    cfg: {} as never, api: {} as never, client: apiClient(() => "tok", fetcher as typeof fetch),
    reload: async () => {}, signOut: async () => {},
    me: { sub: "s", email: "a@b.c", name: null, organizations: [{ id: "o1", name: "Acme", slug: "acme", role }] },
  });
}

const open = (path: string, search = "") =>
  render(
    <MemoryRouter initialEntries={[{ pathname: path, search }]}>
      <Routes>
        <Route path="/orgs/:orgId/stories/:itemId" element={<StoryEditor />} />
        <Route path="/orgs/:orgId/stories/:itemId/review" element={<ReviewStory />} />
      </Routes>
    </MemoryRouter>,
  );

const reads = (saved: unknown[], marked: string[]) => async (req: Request) => {
  const path = new URL(req.url).pathname;
  if (req.method === "POST" && path.endsWith("/ready")) {
    const lang = path.split("/").at(-2)!;
    marked.push(lang);
    return json({ lang, state: "ready", version_id: "v2" });
  }
  if (req.method === "POST") {
    saved.push(await req.json());
    return json({ id: "v3", number: 3 }, 201);
  }
  const v = path.match(/\/versions\/(v\d)$/);
  if (v) return json(versions[v[1]]);
  return json(item());
};

afterEach(() => vi.restoreAllMocks());

describe("language variants", () => {
  it("opens another language's latest version and saves in that language", async () => {
    const saved: { lang: string; body: unknown }[] = [];
    withSession(reads(saved, []));
    open("/orgs/o1/stories/i1", "?lang=hi");
    const story = (await screen.findByLabelText("Story")) as HTMLTextAreaElement;
    expect(story.value).toBe("यह 7 से 2 से पास हुआ।");
    expect(screen.getByText(/editing the/)).toBeTruthy();
    fireEvent.change(story, { target: { value: "यह 7 के मुकाबले 2 से पास हुआ।" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await screen.findByText("Saved as version 3.");
    expect(saved[0].lang).toBe("hi");
  });

  it("starts a new language from the primary text", async () => {
    const saved: { lang: string; title: string }[] = [];
    withSession(reads(saved, []));
    open("/orgs/o1/stories/i1", "?lang=fr");
    const story = (await screen.findByLabelText("Story")) as HTMLTextAreaElement;
    expect(story.value).toBe("It passed 7 to 2.");
    await screen.findByText("This fr version starts from the en text. Translate it, then save.");
    const save = screen.getByRole("button", { name: "Save" }) as HTMLButtonElement;
    expect(save.disabled).toBe(false);
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Le conseil adopte le budget" } });
    fireEvent.click(save);
    await screen.findByText("Saved as version 3.");
    expect(saved[0]).toMatchObject({ lang: "fr", title: "Le conseil adopte le budget" });
  });

  it("lists languages on the review screen and marks a draft ready", async () => {
    const marked: string[] = [];
    withSession(reads([], marked), "owner");
    open("/orgs/o1/stories/i1/review");
    await screen.findByText("en (primary)");
    expect(screen.getByRole("link", { name: "Edit hi" }).getAttribute("href")).toBe("/orgs/o1/stories/i1?lang=hi");
    expect(screen.queryByRole("button", { name: "Mark en ready" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Mark hi ready" }));
    await screen.findByText("hi marked ready.");
    expect(marked).toEqual(["hi"]);
  });

  it("opens the editor on a new language", async () => {
    withSession(reads([], []));
    open("/orgs/o1/stories/i1");
    fireEvent.change(await screen.findByLabelText(/Add a language/), { target: { value: "ta" } });
    fireEvent.click(screen.getByRole("button", { name: "Start translation" }));
    await screen.findByText("This ta version starts from the en text. Translate it, then save.");
    await waitFor(() => expect(screen.getByText(/editing the/)).toBeTruthy());
  });

  it("drafts a new language by machine translation and lists the glossary terms it lost", async () => {
    const posts: string[] = [];
    let reads = 0;
    withSession(async (req) => {
      const path = new URL(req.url).pathname;
      if (req.method === "POST" && path.endsWith("/translate")) {
        posts.push(path);
        return json({ variant: { lang: "ta", state: "draft", version_id: "v3" }, version_id: "v3", missing_terms: ["Lok Sabha"] });
      }
      const v = path.match(/\/versions\/(v\d)$/);
      if (v) return json(versions[v[1]]);
      reads += 1;
      return json(item());
    });
    open("/orgs/o1/stories/i1");
    const box = await screen.findByLabelText(/Add a language/);
    const ai = screen.getByRole("button", { name: "Draft with AI translation" }) as HTMLButtonElement;
    expect(ai.disabled).toBe(true);
    fireEvent.change(box, { target: { value: "en" } });
    expect(ai.disabled).toBe(true);
    fireEvent.change(box, { target: { value: " ta " } });
    const before = reads;
    fireEvent.click(ai);
    await screen.findByText(/Drafted ta by machine translation, marked as AI-written\..*glossary terms: Lok Sabha\./);
    expect(posts).toEqual(["/api/cms/items/i1/variants/ta/translate"]);
    await waitFor(() => expect(reads).toBeGreaterThan(before));
    expect((box as HTMLInputElement).value).toBe("");
  });

  it("says plainly when machine translation isn't set up", async () => {
    withSession(async (req) => {
      const path = new URL(req.url).pathname;
      if (req.method === "POST" && path.endsWith("/translate"))
        return json({ error: { type: "http_error", message: "machine translation is not set up" } }, 404);
      const v = path.match(/\/versions\/(v\d)$/);
      return json(v ? versions[v[1]] : item());
    });
    open("/orgs/o1/stories/i1");
    fireEvent.change(await screen.findByLabelText(/Add a language/), { target: { value: "ta" } });
    fireEvent.click(screen.getByRole("button", { name: "Draft with AI translation" }));
    expect(await screen.findByText("Machine translation isn't set up on this server.")).toBeTruthy();
  });

  it("translates a draft language again after asking", async () => {
    const posts: string[] = [];
    withSession(async (req) => {
      const path = new URL(req.url).pathname;
      if (req.method === "POST" && path.endsWith("/translate")) {
        posts.push(path);
        return json({ variant: { lang: "hi", state: "draft", version_id: "v3" }, version_id: "v3", missing_terms: [] });
      }
      const v = path.match(/\/versions\/(v\d)$/);
      return json(v ? versions[v[1]] : item());
    }, "owner");
    open("/orgs/o1/stories/i1/review");
    await screen.findByText("en (primary)");
    expect(screen.queryByRole("button", { name: "Translate en again with AI" })).toBeNull();
    const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
    fireEvent.click(screen.getByRole("button", { name: "Translate hi again with AI" }));
    expect(posts).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: "Translate hi again with AI" }));
    await screen.findByText("Drafted hi by machine translation, marked as AI-written. Someone still checks it and marks it ready.");
    expect(posts).toEqual(["/api/cms/items/i1/variants/hi/translate"]);
    expect(confirm.mock.calls[0][0]).toMatch(/Earlier hi versions are kept/);
  });
});
