import { describe, expect, it } from "vitest";
import { age, badges, collectionStats, funnelSteps, rebalance, salary, splitList } from "./format";
import type { Match } from "./types";

const match = (over: Partial<Match>): Match => ({
  final_score: 80,
  label: "strong",
  flags: [],
  filter_reason: null,
  retrieval_score: null,
  rerank_score: null,
  taste_score: null,
  llm_result: null,
  explore_role: null,
  ...over,
});

describe("rebalance", () => {
  it("keeps the weights adding up to 1", () => {
    const w = rebalance({ ai: 0.5, retrieval: 0.3, freshness: 0.1, taste: 0.1 }, "ai", 0.7);
    expect(w.ai).toBeCloseTo(0.7);
    expect(w.retrieval).toBeCloseTo(0.18);
    expect(w.ai + w.retrieval + w.freshness + w.taste).toBeCloseTo(1, 6);
  });

  it("shares the rest equally when the others are all zero", () => {
    const w = rebalance({ a: 1, b: 0, c: 0 }, "a", 0.4);
    expect(w).toEqual({ a: 0.4, b: 0.3, c: 0.3 });
  });
});

describe("badges", () => {
  it("shows the label, stretch and AI pick", () => {
    const b = badges({ match: match({ flags: ["stretch", "ai_pick", "explore"] }), status: null });
    expect(b.map((x) => x.text)).toEqual(["Strong", "Stretch", "AI pick"]);
  });

  it("marks hidden and applied jobs", () => {
    const status = { job_id: 1, status: "applied" as const, notes: null, updated_at: "" };
    const b = badges({ match: match({ label: "hidden" }), status });
    expect(b.map((x) => x.text)).toEqual(["Hidden", "Applied"]);
  });
});

describe("small formatters", () => {
  it("age", () => {
    const now = new Date("2026-01-10T12:00:00Z");
    expect(age("2026-01-10T11:30:00Z", now)).toBe("30m");
    expect(age("2026-01-10T07:00:00Z", now)).toBe("5h");
    expect(age("2026-01-07T12:00:00Z", now)).toBe("3d");
    expect(age(null, now)).toBe("");
  });

  it("salary", () => {
    expect(salary(120000, 150000, "USD")).toBe("$120k–$150k");
    expect(salary(null, 90000, "EUR")).toBe("EUR 90k");
    expect(salary(null, null, null)).toBe("");
  });

  it("funnel steps keep order and skip missing ones", () => {
    expect(funnelSteps({ judged: 40, fetched: 1000, strong: 5 })).toEqual([
      { name: "Fetched", value: 1000 },
      { name: "Judged", value: 40 },
      { name: "Strong", value: 5 },
    ]);
  });

  it("collection stats keep order and skip missing ones", () => {
    expect(collectionStats({ new: 12, companies_polled: 300, companies_not_due: 4200 })).toEqual([
      { name: "Boards polled", value: 300 },
      { name: "Not due (tier)", value: 4200 },
      { name: "New jobs", value: 12 },
    ]);
    expect(collectionStats(undefined)).toEqual([]);
  });

  it("splitList", () => {
    expect(splitList(" a, b ,, c ")).toEqual(["a", "b", "c"]);
  });
});
