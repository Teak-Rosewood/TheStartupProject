import { act, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ArticlePage } from "./ArticlePage";
import { Blocks } from "./Blocks";
import type { Correction, ReadingProgress } from "./types";

const correction: Correction = {
  id: "c1", slug: "budget-vote", type: "article", title: "Council passes the budget", kind: "correction",
  note: "The vote was 7 to 2, not 6 to 3.", at: "2026-12-12T10:00:00Z", from_version: "v1", to_version: "v2",
};

describe("Blocks", () => {
  it("renders the editor's blocks and the other built-in types as text", () => {
    render(
      <Blocks
        blocks={[
          { type: "heading", text: "The vote" },
          { type: "paragraph", text: "<b>It passed</b> 7 to 2." },
          { type: "quote", text: "A fair budget.", cite: "The mayor" },
          { type: "list", items: ["Roads", "Schools"], ordered: true },
          { type: "image", src: "https://cdn.example/a.jpg", alt: "The chamber", caption: "Tuesday's vote" },
          { type: "embed", html: "<script>alert(1)</script>" },
        ]}
      />,
    );
    expect(screen.getByRole("heading", { level: 2, name: "The vote" })).toBeTruthy();
    expect(screen.getByText("<b>It passed</b> 7 to 2.")).toBeTruthy(); // text, never HTML
    expect(screen.getByText("The mayor")).toBeTruthy();
    expect(screen.getAllByRole("listitem").map((li) => li.textContent)).toEqual(["Roads", "Schools"]);
    expect(screen.getByRole("img", { name: "The chamber" }).getAttribute("src")).toBe("https://cdn.example/a.jpg");
    expect(document.querySelector("script")).toBeNull();
  });

  it("drops images whose address is not a web address", () => {
    render(<Blocks blocks={[{ type: "image", src: "javascript:alert(1)", alt: "x" }]} />);
    expect(screen.queryByRole("img")).toBeNull();
  });

  it("shows the label of an AI-generated image, and only for one", () => {
    const pic = { type: "image", src: "https://cdn.example/a.png", alt: "A chamber" };
    render(
      <Blocks
        blocks={[
          { ...pic, ai_image: "img1", ai_label: "AI-generated illustration", caption: "The new hall" },
          { ...pic, ai_label: "Not an AI image" },
        ]}
      />,
    );
    const label = screen.getByText("AI-generated illustration");
    expect(label.tagName).toBe("FIGCAPTION");
    expect(label.className).toBe("tsp-reader-ai-label");
    expect(screen.getByText("The new hall")).toBeTruthy();
    expect(screen.queryByText("Not an AI image")).toBeNull();
  });

  it("lets the product draw its own block types first", () => {
    render(
      <Blocks
        blocks={[{ type: "poll_slot" }, { type: "paragraph", text: "Plain." }]}
        renderBlock={(b) => (b.type === "poll_slot" ? <div>Poll goes here</div> : undefined)}
      />,
    );
    expect(screen.getByText("Poll goes here")).toBeTruthy();
    expect(screen.getByText("Plain.")).toBeTruthy();
  });
});

describe("ArticlePage", () => {
  const article = {
    title: "Council passes the budget",
    summary: "A short summary.",
    lang: "en",
    byline: "Ann Editor",
    publishedAt: "2026-12-10T09:00:00Z",
    body: [{ type: "paragraph", text: "It passed 7 to 2." }],
    disclosures: [{ type: "ai_assistance", text: "A draft was written with AI and checked by an editor." }],
  };

  it("shows the header, disclosures, body, corrections and what the product adds", () => {
    render(
      <ArticlePage article={article} corrections={[correction]} before={<p>Before poll</p>}>
        <p>Takes</p>
      </ArticlePage>,
    );
    expect(screen.getByRole("heading", { level: 1, name: "Council passes the budget" })).toBeTruthy();
    expect(screen.getByText("Ann Editor")).toBeTruthy();
    expect(screen.getByRole("complementary", { name: "About this article" }).textContent).toContain(
      "AI assistance: A draft was written with AI",
    );
    const log = screen.getByRole("region", { name: "Corrections and updates" });
    expect(log.textContent).toContain("Correction");
    expect(log.textContent).toContain("The vote was 7 to 2, not 6 to 3.");
    expect(screen.getByText("Updated", { exact: false })).toBeTruthy(); // the correction's date
    const text = document.body.textContent ?? "";
    expect(text.indexOf("Before poll")).toBeLessThan(text.indexOf("It passed"));
    expect(text.indexOf("It passed")).toBeLessThan(text.indexOf("Takes"));
  });

  it("shows the preview prompt where a paywalled body stops", () => {
    render(<ArticlePage article={article} preview={<button>Subscribe to keep reading</button>} />);
    expect(screen.getByRole("button", { name: "Subscribe to keep reading" })).toBeTruthy();
  });
});

describe("ArticlePage reading progress", () => {
  it("counts the next article from zero", async () => {
    vi.useFakeTimers();
    try {
      const first = vi.fn();
      const second = vi.fn();
      const page = (title: string, onProgress: (p: ReadingProgress) => void) => (
        <ArticlePage article={{ title, body: [] }} onProgress={onProgress} />
      );
      const { rerender } = render(page("Budget", first));
      await act(() => vi.advanceTimersByTimeAsync(30000));
      expect(first.mock.calls.at(-1)![0].dwell).toBe(30);
      rerender(page("Schools", second));
      await act(() => vi.advanceTimersByTimeAsync(15000));
      expect(second.mock.calls.at(-1)![0].dwell).toBe(15);
    } finally {
      vi.useRealTimers();
    }
  });
});
