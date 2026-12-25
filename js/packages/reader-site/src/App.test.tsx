import { cleanup, render, screen, waitFor } from "@testing-library/react";
import type { Story, StorySummary } from "@tsp/reader";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it } from "vitest";
import { App, toArticle, type SiteApi } from "./App";

afterEach(cleanup);

const summary = (slug: string, title: string): StorySummary => ({
  id: slug, lang: "en", published_at: "2026-12-01T00:00:00Z", reading_seconds: 60, slug,
  summary: `About ${title}`, title, topics: ["energy"], type: "article",
});

const story: Story = {
  ...summary("grid", "The grid"),
  author_kind: "human", body: [{ type: "paragraph", text: "Body text." }], disclosures: [],
  langs: ["en"], updated_at: "2026-12-02T00:00:00Z", version_id: "v1",
} as Story;

function fakeApi(over: Partial<SiteApi> = {}): SiteApi {
  return {
    stories: async () => ({ stories: [summary("grid", "The grid")], total: 1 }),
    topics: async () => [],
    months: async () => [],
    related: async () => [summary("wind", "Wind farms")],
    story: async () => story,
    corrections: async () => [],
    ...over,
  };
}

const at = (path: string, api: SiteApi) =>
  render(<MemoryRouter initialEntries={[path]}><App api={api} title="Daily" /></MemoryRouter>);

describe("reader site", () => {
  it("lists stories and links each to its page", async () => {
    at("/", fakeApi());
    const link = await screen.findByRole("link", { name: /The grid/ });
    expect(link.getAttribute("href")).toBe("/stories/grid");
  });

  it("shows a story with its related stories", async () => {
    at("/stories/grid", fakeApi());
    expect(await screen.findByText("Body text.")).toBeTruthy();
    expect(await screen.findByRole("link", { name: /Wind farms/ })).toBeTruthy();
  });

  it("says so when the story is missing, and works without a corrections log", async () => {
    at("/stories/nope", fakeApi({ story: async () => { throw new Error("404"); } }));
    await waitFor(() => expect(screen.getByRole("alert").textContent).toContain("could not be found"));
    cleanup();
    at("/stories/grid", fakeApi({ corrections: async () => { throw new Error("404"); } }));
    expect(await screen.findByText("Body text.")).toBeTruthy();
  });

  it("offers a prompt where a paywalled preview stops", async () => {
    at("/stories/grid", fakeApi({ story: async () => ({ ...story, preview: true }) }));
    expect(await screen.findByText(/Subscribe to read the rest/)).toBeTruthy();
  });

  it("maps a story onto the article shape", () => {
    expect(toArticle(story)).toMatchObject({ title: "The grid", publishedAt: "2026-12-01T00:00:00Z" });
  });
});
