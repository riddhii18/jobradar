import { describe, expect, it } from "vitest";
import { formatDuration, funnelValue, pct, topCounts } from "./insights";
import type { InsightRun } from "./types";

describe("insights helpers", () => {
  it("formats percentages and durations", () => {
    expect(pct(0.425)).toBe("43%");
    expect(pct(null)).toBe("–");
    expect(formatDuration(42.4)).toBe("42 s");
    expect(formatDuration(65)).toBe("1 min 05 s");
    expect(formatDuration(null)).toBe("–");
  });

  it("reads funnel numbers and skips text", () => {
    const run = { funnel: { strong: 3, skipped: "no parsed resume yet" } } as unknown as InsightRun;
    expect(funnelValue(run, "strong")).toBe(3);
    expect(funnelValue(run, "skipped")).toBe(0);
    expect(funnelValue(run, "missing")).toBe(0);
  });

  it("folds small counts into other", () => {
    expect(topCounts({ a: 1, b: 5, c: 3 }, 2)).toEqual([
      ["b", 5],
      ["c", 3],
      ["other", 1],
    ]);
    expect(topCounts({ a: 1 })).toEqual([["a", 1]]);
  });
});
