import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { fromText, slugify, toText } from "./blocks";
import { apiClient } from "./client";
import { NewStory, StoryEditor } from "./editor";
import * as session from "./session";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

const item = (over: Record<string, unknown> = {}) => ({
  id: "i1", type: "article", slug: "budget-vote", state: "draft", lang: "en",
  current_version_id: "v1", published_version_id: null, publish_at: null, lifecycle: "open",
  review_due_at: null, frozen_at: null, frozen_reason: null, topics: [], versions: [], ...over,
});
const poll = { type: "poll", poll_id: "p1" };
const version = {
  id: "v1", number: 1, lang: "en", title: "Council passes the budget", author_kind: "mixed",
  body: [{ type: "heading", text: "The vote" }, { type: "paragraph", text: "It passed 7 to 2." }, poll],
  summary: "Short.", disclosures: [{ type: "ai_assistance", text: "AI drafted the summary." }, { type: "conflict", text: "None." }],
  change_note: "", created_by: "ann", created_at: "2026-12-10T09:00:00Z",
};

function withSession(handler: (req: Request) => Response | Promise<Response>) {
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) =>
    handler(input instanceof Request ? input : new Request(input, init)),
  );
  vi.spyOn(session, "useSession").mockReturnValue({
    cfg: {} as never, api: {} as never, client: apiClient(() => "tok", fetcher as typeof fetch),
    reload: async () => {}, signOut: async () => {},
    me: { sub: "s", email: "a@b.c", name: null, organizations: [{ id: "o1", name: "Acme", slug: "acme", role: "member" }] },
  });
}

const routes = (path: string, state?: unknown) =>
  render(
    <MemoryRouter initialEntries={[{ pathname: path, state }]}>
      <Routes>
        <Route path="/orgs/:orgId/stories/new" element={<NewStory />} />
        <Route path="/orgs/:orgId/stories/:itemId" element={<StoryEditor />} />
      </Routes>
    </MemoryRouter>,
  );

afterEach(() => vi.restoreAllMocks());

describe("blocks", () => {
  it("round-trips paragraphs and headings and keeps other blocks", () => {
    const { text, kept } = toText(version.body);
    expect(text).toBe("## The vote\n\nIt passed 7 to 2.\n\n[[block 1: poll]]");
    expect(kept).toEqual([poll]);
    expect(fromText(text, kept)).toEqual(version.body);
    expect(fromText("one\r\n\r\n\n  two  \n\n")).toEqual([
      { type: "paragraph", text: "one" },
      { type: "paragraph", text: "two" },
    ]);
  });

  it("writes quotes, lists and sub-headings as text in the reader's shapes", () => {
    const body = [
      { type: "heading", level: 3, text: "What they said" },
      { type: "quote", text: "We kept every promise.\nEvery one.", cite: "The mayor" },
      { type: "quote", text: "No source." },
      { type: "list", items: ["Roads", "Schools"] },
      { type: "list", ordered: true, items: ["Vote", "Count"] },
    ];
    const { text, kept } = toText(body);
    expect(kept).toEqual([]);
    expect(text).toBe(
      "### What they said\n\n> We kept every promise.\n> Every one.\n> — The mayor\n\n> No source.\n\n- Roads\n- Schools\n\n1. Vote\n2. Count",
    );
    expect(fromText(text)).toEqual(body);
    expect(fromText("* a\n* b\n\n1) x\n2) y\n\n> said it\n> -- Ann")).toEqual([
      { type: "list", items: ["a", "b"] },
      { type: "list", ordered: true, items: ["x", "y"] },
      { type: "quote", text: "said it", cite: "Ann" },
    ]);
  });

  it("edits blocks as text whatever order their keys come back in", () => {
    // Postgres jsonb returns keys shortest first, so "text" comes before "type".
    const body = [
      { text: "Trains ran late.", type: "paragraph" },
      { text: "Why", type: "heading", level: 3 },
      { cite: "Ann", text: "Late again.", type: "quote" },
      { type: "list", items: ["a", "b"], ordered: true },
    ];
    const { text, kept } = toText(body);
    expect(kept).toEqual([]);
    expect(text).toBe("Trains ran late.\n\n### Why\n\n> Late again.\n> — Ann\n\n1. a\n2. b");
    expect(fromText(text)).toEqual(body);
  });

  it("keeps other blocks where they are, and never loses one", () => {
    const image = { type: "image", src: "https://x.test/a.png", alt: "A" };
    const odd = { type: "paragraph", text: "- looks like a list" }; // would come back as a list
    const body = [{ type: "paragraph", text: "One." }, poll, { type: "paragraph", text: "Two." }, image, odd];
    const { text, kept } = toText(body);
    expect(text).toBe("One.\n\n[[block 1: poll]]\n\nTwo.\n\n[[block 2: image]]\n\n[[block 3: paragraph]]");
    expect(fromText(text, kept)).toEqual(body);
    // moving a marker moves the block; a removed or repeated marker never drops or doubles one
    const moved = "[[block 2: image]]\n\nOne.\n\nTwo.\n\n[[block 2]]\n\n[[block 9: x]]";
    expect(fromText(moved, kept)).toEqual([
      image,
      { type: "paragraph", text: "One." },
      { type: "paragraph", text: "Two." },
      poll,
      odd,
    ]);
  });

  it("makes slugs the API accepts", () => {
    expect(slugify("  Café: The Budget Vote! ")).toBe("cafe-the-budget-vote");
    expect(slugify("x".repeat(250))).toHaveLength(200);
  });
});

describe("story editor", () => {
  it("creates a story and opens it with the title filled in", async () => {
    const sent: unknown[] = [];
    withSession(async (req) => {
      const path = new URL(req.url).pathname;
      if (req.method === "POST") {
        sent.push([path, req.headers.get("x-org-id"), await req.json()]);
        return json(item({ current_version_id: null }), 201);
      }
      return json(item({ current_version_id: null }));
    });
    routes("/orgs/o1/stories/new");
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Council Passes the Budget" } });
    expect((screen.getByLabelText("Address (slug)") as HTMLInputElement).value).toBe("council-passes-the-budget");
    fireEvent.click(screen.getByRole("button", { name: "Create and start writing" }));
    await screen.findByRole("button", { name: "Save" });
    expect((screen.getByLabelText("Title") as HTMLInputElement).value).toBe("Council Passes the Budget");
    expect(sent).toEqual([["/api/cms/items", "o1", { type: "article", slug: "council-passes-the-budget" }]]);
  });

  it("loads the current version and saves an edit as a new version", async () => {
    const saved: unknown[] = [];
    withSession(async (req) => {
      const path = new URL(req.url).pathname;
      if (req.method === "POST") {
        saved.push(await req.json());
        return json({ id: "v2", number: 2 }, 201);
      }
      if (path.endsWith("/versions/v1")) return json(version);
      return json(item({ current_version_id: saved.length ? "v2" : "v1" }));
    });
    routes("/orgs/o1/stories/i1");
    const story = (await screen.findByLabelText("Story")) as HTMLTextAreaElement;
    expect(story.value).toBe("## The vote\n\nIt passed 7 to 2.\n\n[[block 1: poll]]");
    expect(screen.getByText(/1 block the text editor cannot show \(poll\)/)).toBeTruthy();
    expect((screen.getByLabelText(/AI disclosure/) as HTMLTextAreaElement).value).toBe("AI drafted the summary.");
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);

    fireEvent.change(story, {
      target: { value: "## The vote\n\nIt passed 7 to 2.\n\n[[block 1: poll]]\n\nThe mayor abstained." },
    });
    fireEvent.change(screen.getByLabelText(/Change note/), { target: { value: "added the mayor" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.getByText("Saved as version 2.")).toBeTruthy());
    expect(saved).toEqual([
      {
        lang: "en",
        title: "Council passes the budget",
        summary: "Short.",
        body: [
          { type: "heading", text: "The vote" },
          { type: "paragraph", text: "It passed 7 to 2." },
          poll,
          { type: "paragraph", text: "The mayor abstained." },
        ],
        author_kind: "mixed",
        disclosures: [{ type: "conflict", text: "None." }, { type: "ai_assistance", text: "AI drafted the summary." }],
        change_note: "added the mayor",
      },
    ]);
    expect((screen.getByLabelText("Story") as HTMLTextAreaElement).value).toContain("The mayor abstained.");
  });

  it("drops the AI disclosure when the story is marked as written by people", async () => {
    const saved: { disclosures: unknown[]; author_kind: string }[] = [];
    withSession(async (req) => {
      const path = new URL(req.url).pathname;
      if (req.method === "POST") {
        saved.push(await req.json());
        return json({ id: "v2", number: 2 }, 201);
      }
      if (path.endsWith("/versions/v1")) return json(version);
      return json(item());
    });
    routes("/orgs/o1/stories/i1");
    fireEvent.change(await screen.findByLabelText("Who wrote it"), { target: { value: "human" } });
    expect(screen.queryByLabelText(/AI disclosure/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0].author_kind).toBe("human");
    expect(saved[0].disclosures).toEqual([{ type: "conflict", text: "None." }]);
  });

  it("saves unsaved changes before submitting for review", async () => {
    const calls: string[] = [];
    let state = "draft";
    withSession((req) => {
      const path = new URL(req.url).pathname;
      if (req.method === "POST") {
        calls.push(path);
        if (path.endsWith("/submit")) {
          state = "in_review";
          return json(item({ state }));
        }
        return json({ id: "v2", number: 2 }, 201);
      }
      if (path.endsWith("/versions/v1")) return json(version);
      return json(item({ state, current_version_id: calls.length ? "v2" : "v1" }));
    });
    routes("/orgs/o1/stories/i1");
    fireEvent.change(await screen.findByLabelText("Title"), { target: { value: "Budget passes" } });
    fireEvent.click(screen.getByRole("button", { name: "Submit for review" }));
    await waitFor(() => expect(screen.getByText("Sent for review.")).toBeTruthy());
    expect(calls).toEqual(["/api/cms/items/i1/versions", "/api/cms/items/i1/submit"]);
    await waitFor(() => expect(screen.getByText(/sends this story back to draft/)).toBeTruthy());
    expect(screen.queryByRole("button", { name: "Submit for review" })).toBeNull();
  });

  it("shows the API's error when a save fails", async () => {
    withSession((req) => {
      const path = new URL(req.url).pathname;
      if (req.method === "POST") return json({ error: { type: "http_error", message: "author_kind must be human, ai or mixed" } }, 409);
      if (path.endsWith("/versions/v1")) return json(version);
      return json(item());
    });
    routes("/orgs/o1/stories/i1");
    fireEvent.change(await screen.findByLabelText("Summary"), { target: { value: "Longer." } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect((await screen.findByRole("alert")).textContent).toContain("author_kind must be human, ai or mixed");
  });

  it("saves topics on their own, without a new version", async () => {
    const sent: unknown[] = [];
    withSession(async (req) => {
      const path = new URL(req.url).pathname;
      if (req.method === "PUT") {
        sent.push([path, await req.json()]);
        return json(item({ topics: ["city hall", "money"] }));
      }
      if (path.endsWith("/versions/v1")) return json(version);
      return json(item({ topics: ["money"] }));
    });
    routes("/orgs/o1/stories/i1");
    const topics = (await screen.findByLabelText("Topics")) as HTMLInputElement;
    expect(topics.value).toBe("money");
    fireEvent.change(topics, { target: { value: "City Hall, money, " } });
    fireEvent.click(screen.getByRole("button", { name: "Save topics" }));
    await waitFor(() => expect(screen.getByText("Topics saved.")).toBeTruthy());
    expect(sent).toEqual([["/api/cms/items/i1/topics", { topics: ["City Hall", "money"] }]]);
    expect(topics.value).toBe("city hall, money");
  });
});

describe("story editor while the network is slow", () => {
  it("keeps what was typed during a save as unsaved", async () => {
    let answer: (r: Response) => void = () => {};
    let asked = false;
    withSession(async (req) => {
      const path = new URL(req.url).pathname;
      if (req.method === "POST")
        return new Promise<Response>((done) => {
          answer = done;
          asked = true;
        });
      if (path.endsWith("/versions/v1")) return json(version);
      return json(item());
    });
    routes("/orgs/o1/stories/i1");
    const story = await screen.findByLabelText("Story");
    fireEvent.change(story, { target: { value: "First edit." } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    fireEvent.change(story, { target: { value: "First edit. And one more line." } });
    fireEvent.change(screen.getByLabelText(/Change note/), { target: { value: "one more line" } });
    await waitFor(() => expect(asked).toBe(true));
    await act(async () => answer(json({ id: "v2", number: 2 }, 201)));
    await waitFor(() => expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(false));
    expect((screen.getByLabelText(/Change note/) as HTMLInputElement).value).toBe("one more line");
  });

  it("never offers one language's text to be saved as another's", async () => {
    const hindi = new Promise<Response>(() => {});
    const variants = [
      { lang: "en", state: "draft", version_id: "v1" },
      { lang: "hi", state: "draft", version_id: "vh" },
    ];
    withSession(async (req) => {
      const path = new URL(req.url).pathname;
      if (path.endsWith("/versions/vh")) return hindi;
      if (path.endsWith("/versions/v1")) return json(version);
      return json(item({ variants }));
    });
    routes("/orgs/o1/stories/i1");
    fireEvent.change(await screen.findByLabelText("Story"), { target: { value: "English, not saved." } });
    fireEvent.click(screen.getByRole("link", { name: "Edit hi" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Save" })).toBeNull());
  });

  it("shows each language its own text after a save and a switch there and back", async () => {
    let current = "v1";
    withSession(async (req) => {
      const path = new URL(req.url).pathname;
      if (req.method === "POST") {
        current = "v2";
        return json({ id: "v2", number: 2 }, 201);
      }
      if (path.endsWith("/versions/v1")) return json(version);
      if (path.endsWith("/versions/v2")) return json({ ...version, id: "v2", body: [{ type: "paragraph", text: "English, saved." }] });
      if (path.endsWith("/versions/vh")) return json({ ...version, id: "vh", lang: "hi", body: [{ type: "paragraph", text: "Hindi." }] });
      return json(
        item({
          current_version_id: current,
          variants: [
            { lang: "en", state: "draft", version_id: current },
            { lang: "hi", state: "draft", version_id: "vh" },
          ],
        }),
      );
    });
    routes("/orgs/o1/stories/i1");
    const story = async () => (await screen.findByLabelText("Story")) as HTMLTextAreaElement;
    fireEvent.change(await story(), { target: { value: "English, saved." } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await screen.findByText("Saved as version 2.");
    fireEvent.click(await screen.findByRole("link", { name: "Edit hi" }));
    await waitFor(async () => expect((await story()).value).toBe("Hindi."));
    fireEvent.click(screen.getByRole("link", { name: "Edit en" }));
    await waitFor(async () => expect((await story()).value).toBe("English, saved."));
  });
});
