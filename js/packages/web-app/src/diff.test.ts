import { describe, expect, it } from "vitest";
import { wordDiff } from "./diff";

describe("wordDiff", () => {
  it("marks changed words and keeps the rest", () => {
    expect(wordDiff("It passed 7 to 2.", "It passed 8 to 1 today.")).toEqual([
      { op: "same", text: "It passed " },
      { op: "del", text: "7" },
      { op: "ins", text: "8" },
      { op: "same", text: " to " },
      { op: "del", text: "2." },
      { op: "ins", text: "1 today." },
    ]);
  });

  it("handles empty sides and identical text", () => {
    expect(wordDiff("", "New words")).toEqual([{ op: "ins", text: "New words" }]);
    expect(wordDiff("Old words", "")).toEqual([{ op: "del", text: "Old words" }]);
    expect(wordDiff("Same text", "Same text")).toEqual([{ op: "same", text: "Same text" }]);
  });

  it("shows a very long paragraph whole", () => {
    const long = "word ".repeat(3000);
    expect(wordDiff(long, long + "more").map((p) => p.op)).toEqual(["del", "ins"]);
  });
});
