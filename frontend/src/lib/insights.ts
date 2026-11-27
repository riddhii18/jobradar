// Pure helpers for the Insights page (tested in insights.test.ts).
import type { EvalStage, InsightRun, Weights } from "./types";

export const STAGE_NAMES: [EvalStage, string][] = [
  ["retrieval", "Retrieval only"],
  ["rerank", "+ Rerank"],
  ["llm", "+ LLM judge"],
  ["final", "Final score"],
];

export const WEIGHT_PARTS: [keyof Weights, string][] = [
  ["ai", "AI judge"],
  ["retrieval", "Retrieval + rerank"],
  ["freshness", "Freshness"],
  ["taste", "My taste"],
];

/** "42%" from 0.42. */
export function pct(x: number | null | undefined, digits = 0): string {
  return x === null || x === undefined ? "–" : `${(x * 100).toFixed(digits)}%`;
}

/** A number from a run's funnel, 0 when missing or not a number (e.g. "skipped"). */
export function funnelValue(run: InsightRun, key: string): number {
  const v = run.funnel[key];
  return typeof v === "number" ? v : 0;
}

/** "1 min 05 s" / "42 s" for a duration in seconds. */
export function formatDuration(seconds: number | null): string {
  if (seconds === null) return "–";
  if (seconds < 60) return `${Math.round(seconds)} s`;
  const m = Math.floor(seconds / 60);
  const s = Math.round(seconds % 60);
  return `${m} min ${String(s).padStart(2, "0")} s`;
}

/** Entries of a count map, biggest first, the rest folded into "other" after `top`. */
export function topCounts(counts: Record<string, number>, top = 6): [string, number][] {
  const sorted = Object.entries(counts).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  if (sorted.length <= top) return sorted;
  const rest = sorted.slice(top).reduce((sum, [, n]) => sum + n, 0);
  return [...sorted.slice(0, top), ["other", rest]];
}
