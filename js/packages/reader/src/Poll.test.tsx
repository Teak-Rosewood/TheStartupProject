import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useMemo } from "react";
import { describe, expect, it, vi } from "vitest";
import { isOpen, PollCard, PollList, usePolls } from "./Poll";
import type { Poll, PollActions, PollAggregate } from "./types";

const poll = (over: Partial<Poll> = {}): Poll => ({
  id: "p1",
  kind: "scale1d",
  axes: { x: { label: "Support", min: 0, max: 10, min_label: "against", max_label: "for" } },
  opens_at: null,
  closes_at: null,
  shift: null,
  mine: { before: null, after: null },
  ...over,
});
const withheld: PollAggregate = { n_before: 3, n_after: 2, before: null, after: null, mean_shift: null, min_k: 20 };

function actions(over: Partial<PollActions> = {}): PollActions {
  return {
    answer: vi.fn(async () => ({ points: 0, shift: null })),
    aggregate: vi.fn(async () => withheld),
    ...over,
  };
}

describe("PollCard", () => {
  it("asks before reading and sends the slider's value", async () => {
    const a = actions();
    const onAnswered = vi.fn();
    render(<PollCard poll={poll()} phase="before" actions={a} onAnswered={onAnswered} />);
    fireEvent.change(screen.getByRole("slider", { name: "Support" }), { target: { value: "3" } });
    fireEvent.click(screen.getByRole("button", { name: "Answer" }));
    await waitFor(() => expect(onAnswered).toHaveBeenCalled());
    expect(a.answer).toHaveBeenCalledWith("p1", "before", 3, null);
    expect(a.aggregate).not.toHaveBeenCalled(); // no results on the 'before' card
  });

  it("asks for both axes on a two-axis poll", async () => {
    const a = actions();
    const p = poll({ kind: "scale2d", axes: { x: { label: "Support", min: 0, max: 10 }, y: { label: "Certainty", min: 0, max: 4 } } });
    render(<PollCard poll={p} phase="before" actions={a} />);
    fireEvent.change(screen.getByRole("slider", { name: "Certainty" }), { target: { value: "1" } });
    fireEvent.click(screen.getByRole("button", { name: "Answer" }));
    await waitFor(() => expect(a.answer).toHaveBeenCalledWith("p1", "before", 5, 1));
  });

  it("cannot take an 'after' without a 'before' unless the poll allows it", () => {
    render(<PollCard poll={poll()} phase="after" actions={actions()} />);
    expect(screen.getByText(/asked for your view before reading/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Answer" })).toBeNull();
  });

  it("takes an 'after' alone when before_required is false", () => {
    const p = poll({ axes: { x: { label: "Support", min: 0, max: 10 }, before_required: false } });
    render(<PollCard poll={p} phase="after" actions={actions()} />);
    expect(screen.getByRole("button", { name: "Answer" })).toBeTruthy();
  });

  it("shows the reader's shift and says when results are withheld", async () => {
    const p = poll({
      shift: [4, null],
      mine: { before: { x: 2, y: null, at: "2026-12-10T09:00:00Z" }, after: { x: 6, y: null, at: "2026-12-10T09:05:00Z" } },
    });
    render(<PollCard poll={p} phase="after" actions={actions()} />);
    expect(screen.getByText("Your answer: Support 6")).toBeTruthy();
    expect(screen.getByText("You moved +4")).toBeTruthy();
    expect(await screen.findByText("Results appear once 20 readers have answered.")).toBeTruthy();
  });

  it("draws the histograms and the mean shift once enough readers answered", async () => {
    const a = actions({
      aggregate: vi.fn(async () => ({
        n_before: 25, n_after: 25, min_k: 20,
        before: [5, 0, 0, 0, 20], after: [[5, 0, 0, 0, 0], [0, 0, 0, 0, 20]],
        mean_shift: { n: 25, dx: 1.5, dy: null },
      })),
    });
    const p = poll({ mine: { before: { x: 2, y: null, at: "t" }, after: { x: 6, y: null, at: "t" } }, shift: [4, null] });
    render(<PollCard poll={p} phase="after" actions={a} />);
    expect(await screen.findByText("Average shift across 25 readers: +1.5")).toBeTruthy();
    expect(screen.getAllByLabelText("0 to 2: 20%")).toHaveLength(2); // before, and after summed over y
    expect(screen.getAllByLabelText("8 to 10: 80%")).toHaveLength(2);
  });

  it("does not take answers outside the poll's window", () => {
    const p = poll({ closes_at: "2026-12-01T00:00:00Z" });
    expect(isOpen(p, new Date("2026-12-02T00:00:00Z"))).toBe(false);
    render(<PollCard poll={p} phase="before" actions={actions()} now={new Date("2026-12-02T00:00:00Z")} />);
    expect(screen.getByText("This poll is not open.")).toBeTruthy();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("shows the API's reason when an answer is refused", async () => {
    const a = actions({ answer: vi.fn(async () => Promise.reject(new Error("you already answered before"))) });
    render(<PollCard poll={poll()} phase="before" actions={a} />);
    fireEvent.click(screen.getByRole("button", { name: "Answer" }));
    expect((await screen.findByRole("alert")).textContent).toBe("you already answered before");
  });
});

describe("usePolls with PollList", () => {
  it("keeps the 'before' and 'after' cards in step after an answer", async () => {
    const a = actions({ answer: vi.fn(async () => ({ points: 0, shift: null })) });
    const source = { polls: vi.fn(async () => [poll()]) };
    function Page() {
      const api = useMemo(() => source, []);
      const state = usePolls(api, "i1");
      return (
        <>
          <PollList state={state} phase="before" actions={a} />
          <p>Article body</p>
          <PollList state={state} phase="after" actions={a} />
        </>
      );
    }
    render(<Page />);
    expect(await screen.findByText(/asked for your view before reading/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Answer" }));
    expect(await screen.findByText("Your answer: Support 5")).toBeTruthy();
    // The 'after' card now asks, because the 'before' is in.
    expect(screen.getByRole("button", { name: "Answer" })).toBeTruthy();
    expect(screen.queryByText(/asked for your view before reading/)).toBeNull();
    expect(source.polls).toHaveBeenCalledTimes(1);
  });
});

describe("usePolls", () => {
  it("forgets the last item's error on the next one", async () => {
    const source = {
      polls: vi.fn(async (item: string) => {
        if (item === "i1") throw new Error("no polls for you");
        return [poll()];
      }),
    };
    function Page({ item }: { item: string }) {
      const state = usePolls(source, item);
      return <p>{state.error ? state.error.message : `${state.polls?.length ?? "no"} polls`}</p>;
    }
    const { rerender } = render(<Page item="i1" />);
    expect(await screen.findByText("no polls for you")).toBeTruthy();
    rerender(<Page item="i2" />);
    expect(await screen.findByText("1 polls")).toBeTruthy();
  });
});
