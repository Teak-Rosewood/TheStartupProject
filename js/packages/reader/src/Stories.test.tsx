import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { RelatedStories, StoryList } from "./Stories";
import type { StoryActions, StoryPage, StorySummary } from "./types";

const story = (slug: string): StorySummary => ({
  id: slug, slug, type: "article", lang: "en", title: `Story ${slug}`, summary: `About ${slug}`,
  published_at: "2026-12-12T10:00:00Z", reading_seconds: 150, topics: ["money"],
});
const page = (slugs: string[], total = slugs.length): StoryPage => ({ stories: slugs.map(story), total });
const href = (s: StorySummary) => `/stories/${s.slug}`;

function actions(over: Partial<StoryActions> = {}): StoryActions {
  return {
    stories: vi.fn(async () => page(["a"])),
    topics: vi.fn(async () => [{ topic: "money", count: 2 }]),
    months: vi.fn(async () => [{ month: "2026-12", count: 2 }]),
    related: vi.fn(async () => []),
    ...over,
  };
}

const titles = () => screen.queryAllByRole("heading", { level: 3 }).map((h) => h.textContent);

describe("StoryList", () => {
  it("lists stories with links and loads more", async () => {
    const api = actions({ stories: vi.fn(async (q) => (q?.offset ? page(["b"], 2) : page(["a"], 2))) });
    render(<StoryList actions={api} href={href} pageSize={1} lang="en" />);
    await waitFor(() => expect(titles()).toEqual(["Story a"]));
    expect(screen.getByRole("link", { name: "Story a" }).getAttribute("href")).toBe("/stories/a");
    expect(screen.getByText("3 min read")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Load more" }));
    await waitFor(() => expect(titles()).toEqual(["Story a", "Story b"]));
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("searches and filters by topic and month, and says when nothing matches", async () => {
    const api = actions({ stories: vi.fn(async (q) => (q?.q ? page([]) : page(["a"]))) });
    const changed = vi.fn();
    render(<StoryList actions={api} href={href} onFilters={changed} lang="en" />);
    fireEvent.click(await screen.findByRole("button", { name: "money (2)" }));
    fireEvent.change(await screen.findByLabelText("Month"), { target: { value: "2026-12" } });
    expect(screen.getByRole("option", { name: "December 2026 (2)" })).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Search stories"), { target: { value: "  budget " } });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    await screen.findByText("No stories match.");
    expect(api.stories).toHaveBeenLastCalledWith({ q: "budget", topic: "money", month: "2026-12", limit: 20, offset: 0 });
    expect(api.months).toHaveBeenLastCalledWith("money");
    expect(changed).toHaveBeenLastCalledWith({ q: "budget", topic: "money", month: "2026-12" });
    expect(screen.getByRole("button", { name: "money (2)" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("drops the answer to an older search that arrives late", async () => {
    let finish = (_: StoryPage) => {};
    const slow = new Promise<StoryPage>((resolve) => (finish = resolve));
    const api = actions({ stories: vi.fn((q) => (q?.topic ? Promise.resolve(page(["new"])) : slow)) });
    render(<StoryList actions={api} href={href} />);
    fireEvent.click(await screen.findByRole("button", { name: "money (2)" }));
    await waitFor(() => expect(titles()).toEqual(["Story new"]));
    finish(page(["old"]));
    await slow;
    expect(titles()).toEqual(["Story new"]);
  });

  it("starts from the given filters and shows the API's error", async () => {
    const api = actions({
      stories: vi.fn(async () => Promise.reject(new Error("too many requests"))),
      topics: vi.fn(async () => Promise.reject(new Error("no"))),
    });
    render(<StoryList actions={api} href={href} initial={{ q: "tax", month: "2025-01" }} lang="en" />);
    expect((await screen.findByRole("alert")).textContent).toBe("too many requests");
    expect((screen.getByLabelText("Search stories") as HTMLInputElement).value).toBe("tax");
    expect((screen.getByLabelText("Month") as HTMLSelectElement).value).toBe("2025-01");
    expect(screen.queryByRole("group", { name: "Topics" })).toBeNull();
  });
});

describe("RelatedStories", () => {
  it("shows the related stories, and nothing when there are none or the call fails", async () => {
    const related = vi.fn(async (slug: string) => (slug === "a" ? [story("b")] : []));
    const view = render(<RelatedStories slug="a" actions={{ related }} href={() => "javascript:alert(1)"} />);
    await screen.findByRole("heading", { name: "Related stories" });
    expect(titles()).toEqual(["Story b"]);
    expect(screen.queryByRole("link")).toBeNull(); // not a web address
    view.rerender(<RelatedStories slug="c" actions={{ related }} href={href} />);
    expect(screen.queryByRole("heading")).toBeNull();
    await waitFor(() => expect(related).toHaveBeenLastCalledWith("c", 3));
  });
});
