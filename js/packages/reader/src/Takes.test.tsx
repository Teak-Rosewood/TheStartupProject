import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { Takes } from "./Takes";
import type { Take, TakeActions } from "./types";

const SIDES = [
  { value: "for", label: "Agree" },
  { value: "against", label: "Disagree" },
];
const take = (id: string, side = "for"): Take => ({
  id, side, body: `Take ${id}`, author: `Reader ${id}`, points: 15, at: "2026-12-11T08:00:00Z",
});

function actions(over: Partial<TakeActions> = {}): TakeActions {
  return {
    takes: vi.fn(async (_item: string, o: { side?: string; offset?: number } = {}) =>
      o.offset ? { total: 3, items: [take("3")] } : { total: 3, items: [take("1"), take("2", "against")] },
    ),
    eligibility: vi.fn(async () => ({ ok: true, reasons: [], onboarding_remaining: [] })),
    submitTake: vi.fn(async () => ({ id: "s1", status: "pending" })),
    ...over,
  };
}

describe("Takes", () => {
  it("lists accepted takes with their side and author, and pages through them", async () => {
    const a = actions();
    render(<Takes itemId="i1" actions={a} sides={SIDES} pageSize={2} />);
    const list = await screen.findByRole("list");
    await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(2));
    expect(within(list).getAllByRole("listitem")[1].textContent).toContain("Disagree Reader 2 · 15 points");
    fireEvent.click(screen.getByRole("button", { name: "Show more" }));
    await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(3));
    expect(a.takes).toHaveBeenLastCalledWith("i1", { side: undefined, limit: 2, offset: 2 });
    expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
  });

  it("filters by side", async () => {
    const a = actions();
    render(<Takes itemId="i1" actions={a} sides={SIDES} />);
    fireEvent.click(await screen.findByRole("button", { name: "Disagree" }));
    await waitFor(() => expect(a.takes).toHaveBeenLastCalledWith("i1", { side: "against", limit: 20, offset: 0 }));
    expect(screen.getByRole("button", { name: "Disagree" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("sends a take for review and says it is pending", async () => {
    const a = actions();
    render(<Takes itemId="i1" actions={a} sides={SIDES} />);
    fireEvent.click(await screen.findByRole("radio", { name: "Disagree" }));
    fireEvent.change(screen.getByLabelText("Your take"), { target: { value: "  The roads money is too low.  " } });
    fireEvent.click(screen.getByRole("button", { name: "Send for review" }));
    expect((await screen.findByRole("status")).textContent).toContain("being reviewed");
    expect(a.submitTake).toHaveBeenCalledWith("i1", "against", "The roads money is too low.");
  });

  it("explains every reason a reader cannot add a take yet", async () => {
    const a = actions({
      eligibility: vi.fn(async () => ({ ok: false, reasons: ["not_subscribed", "not_read"], onboarding_remaining: [] })),
    });
    render(<Takes itemId="i1" actions={a} sides={SIDES} />);
    expect(await screen.findByText("Takes are open to subscribers.")).toBeTruthy();
    expect(screen.getByText("Read the article to the end to add your take.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Send for review" })).toBeNull();
  });

  it("asks a signed-out reader to sign in without calling the signed-in routes", async () => {
    const a = actions();
    render(<Takes itemId="i1" actions={a} sides={SIDES} signedIn={false} signInPrompt={<button>Sign in</button>} />);
    expect(await screen.findByRole("button", { name: "Sign in" })).toBeTruthy();
    expect(a.eligibility).not.toHaveBeenCalled();
  });

  it("shows the moderation refusal the API gives", async () => {
    const a = actions({ submitTake: vi.fn(async () => Promise.reject(new Error("finish onboarding first"))) });
    render(<Takes itemId="i1" actions={a} sides={SIDES} />);
    fireEvent.change(await screen.findByLabelText("Your take"), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: "Send for review" }));
    expect((await screen.findByRole("alert")).textContent).toBe("finish onboarding first");
  });

  it("checks eligibility again when the page says the article was read", async () => {
    const a = actions();
    const { rerender } = render(<Takes itemId="i1" actions={a} sides={SIDES} eligibilityKey={false} />);
    await waitFor(() => expect(a.eligibility).toHaveBeenCalledTimes(1));
    rerender(<Takes itemId="i1" actions={a} sides={SIDES} eligibilityKey={true} />);
    await waitFor(() => expect(a.eligibility).toHaveBeenCalledTimes(2));
  });

  it("drops a slow answer for a side the reader has moved away from", async () => {
    let slow: (p: { total: number; items: Take[] }) => void = () => {};
    const a = actions({
      takes: vi.fn((_item: string, o: { side?: string } = {}) =>
        o.side === "against"
          ? Promise.resolve({ total: 1, items: [take("2", "against")] })
          : new Promise<{ total: number; items: Take[] }>((done) => (slow = done)),
      ),
    });
    render(<Takes itemId="i1" actions={a} sides={SIDES} />);
    fireEvent.click(screen.getByRole("button", { name: "Disagree" }));
    await screen.findByText("Take 2");
    await act(async () => slow({ total: 1, items: [take("1")] }));
    expect(screen.queryByText("Take 1")).toBeNull();
    expect(screen.getByText("Take 2")).toBeTruthy();
  });

  it("starts an empty form on the next article", async () => {
    const a = actions();
    const { rerender } = render(<Takes itemId="i1" actions={a} sides={SIDES} />);
    fireEvent.change(await screen.findByLabelText("Your take"), { target: { value: "About the roads." } });
    rerender(<Takes itemId="i2" actions={a} sides={SIDES} />);
    expect(((await screen.findByLabelText("Your take")) as HTMLTextAreaElement).value).toBe("");
    fireEvent.change(screen.getByLabelText("Your take"), { target: { value: "About schools." } });
    fireEvent.click(screen.getByRole("button", { name: "Send for review" }));
    await screen.findByRole("status");
    rerender(<Takes itemId="i3" actions={a} sides={SIDES} />);
    await screen.findByRole("button", { name: "Send for review" });
    expect(screen.queryByRole("status")).toBeNull();
  });
});
