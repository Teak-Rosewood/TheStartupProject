import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { hasUnseen, loadWhatsNew, SEEN_KEY, WhatsNew } from "./whatsNew";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

const file = {
  entries: [
    { date: "2026-11-02", title: "Older", body: "Before." },
    { date: "2026-12-16", title: "Feedback", body: "Tell us." },
    { date: "not a date", title: "Broken", body: "Skipped." },
    { title: "No date", body: "Skipped." },
  ],
};

const fetcherFor = (res: () => Response) => vi.fn(async () => res()) as unknown as typeof fetch;

beforeEach(() => localStorage.clear());
afterEach(() => vi.restoreAllMocks());

describe("what's new", () => {
  it("keeps valid entries, newest first", async () => {
    const entries = await loadWhatsNew(fetcherFor(() => json(file)));
    expect(entries.map((e) => e.title)).toEqual(["Feedback", "Older"]);
    expect(hasUnseen(entries, "")).toBe(true);
    expect(hasUnseen(entries, "2026-12-16")).toBe(false);
  });

  it("shows nothing when the file is missing or malformed", async () => {
    expect(await loadWhatsNew(fetcherFor(() => new Response("nope", { status: 404 })))).toEqual([]);
    expect(await loadWhatsNew(fetcherFor(() => new Response("{oops", { status: 200 })))).toEqual([]);
    const { container } = render(<WhatsNew fetcher={fetcherFor(() => json({ entries: "x" }))} />);
    await new Promise((r) => setTimeout(r, 0));
    expect(container.textContent).toBe("");
  });

  it("marks unseen entries until they are opened, then remembers in this browser", async () => {
    const fetcher = fetcherFor(() => json(file));
    const first = render(<WhatsNew fetcher={fetcher} />);
    const button = await screen.findByLabelText("What's new (new)");
    fireEvent.click(button);
    expect(screen.getByText("Feedback")).toBeTruthy();
    expect(screen.getByText("Older")).toBeTruthy();
    expect(localStorage.getItem(SEEN_KEY)).toBe("2026-12-16");
    fireEvent.click(screen.getByText("Close"));
    await waitFor(() => expect(screen.getByLabelText("What's new")).toBeTruthy());
    first.unmount();

    render(<WhatsNew fetcher={fetcher} />);
    expect(await screen.findByLabelText("What's new")).toBeTruthy(); // seen: no mark next visit
  });
});
