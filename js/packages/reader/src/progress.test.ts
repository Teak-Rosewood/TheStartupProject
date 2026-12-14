import { describe, expect, it } from "vitest";
import { ReadingTracker } from "./progress";

describe("ReadingTracker", () => {
  it("counts only visible time", () => {
    const t = new ReadingTracker(0);
    t.setVisible(false, 10_000);
    t.setVisible(true, 70_000);
    expect(t.progress(75_000).dwell).toBe(15);
  });

  it("keeps the furthest scroll and notices the end", () => {
    const t = new ReadingTracker(0);
    t.observe(0, 2000, 1000); // top of a 2000px article in a 1000px window: half seen
    expect(t.progress(0)).toMatchObject({ scroll: 0.5, reachedEnd: false });
    t.observe(-1000, 2000, 1000); // scrolled to the bottom
    t.observe(0, 2000, 1000); // and back up
    expect(t.progress(0)).toMatchObject({ scroll: 1, reachedEnd: true });
  });

  it("starts hidden when the page is not visible", () => {
    const t = new ReadingTracker(0, false);
    expect(t.progress(5000).dwell).toBe(0);
  });
});
