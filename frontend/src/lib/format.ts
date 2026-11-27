// Small pure helpers used by the screens (unit-tested in format.test.ts).

import type { CollectionStats, FeedItem, Funnel } from "./types";

/** "3h", "2d", "5w" since an ISO date. */
export function age(iso: string | null, now: Date = new Date()): string {
  if (!iso) return "";
  const minutes = Math.max(0, (now.getTime() - new Date(iso).getTime()) / 60000);
  if (minutes < 60) return `${Math.round(minutes)}m`;
  const hours = minutes / 60;
  if (hours < 24) return `${Math.round(hours)}h`;
  const days = hours / 24;
  if (days < 14) return `${Math.round(days)}d`;
  if (days < 70) return `${Math.round(days / 7)}w`;
  return `${Math.round(days / 30)}mo`;
}

export type Tone = "green" | "blue" | "amber" | "purple" | "gray" | "red";
export type Badge = { text: string; tone: Tone };

/** The labels a job card shows: Strong/Possible from the label, plus Stretch / AI pick. */
export function badges(item: Pick<FeedItem, "match" | "status">): Badge[] {
  const { match } = item;
  const out: Badge[] = [];
  if (match.label === "strong") out.push({ text: "Strong", tone: "green" });
  else if (match.label === "possible") out.push({ text: "Possible", tone: "blue" });
  else if (match.label === "hidden") out.push({ text: "Hidden", tone: "red" });
  if (match.flags.includes("stretch")) out.push({ text: "Stretch", tone: "amber" });
  if (match.flags.includes("ai_pick")) out.push({ text: "AI pick", tone: "purple" });
  else if (match.flags.includes("explore")) out.push({ text: "Explore", tone: "gray" });
  if (item.status?.status === "saved") out.push({ text: "Saved", tone: "gray" });
  if (item.status?.status === "applied") out.push({ text: "Applied", tone: "green" });
  return out;
}

/** The final score is 0..100 on the backend; the chip shows a whole number. */
export function scorePercent(score: number | null): number | null {
  return score === null ? null : Math.round(score);
}

export function scoreTone(percent: number | null): Tone {
  if (percent === null) return "gray";
  if (percent >= 75) return "green";
  if (percent >= 55) return "blue";
  return "gray";
}

/** Salary as "$120k–$150k" (or "" when unknown). */
export function salary(min: number | null, max: number | null, currency: string | null): string {
  if (!min && !max) return "";
  const sign = !currency || currency === "USD" ? "$" : `${currency} `;
  const k = (n: number) => (n >= 1000 ? `${Math.round(n / 1000)}k` : String(n));
  if (min && max && min !== max) return `${sign}${k(min)}–${sign}${k(max)}`;
  return `${sign}${k((min || max) as number)}`;
}

/** The funnel steps, in order, for the Runs screen. Missing steps are skipped. */
export function funnelSteps(funnel: Funnel | undefined): { name: string; value: number }[] {
  if (!funnel) return [];
  const steps: [keyof Funnel, string][] = [
    ["fetched", "Fetched"],
    ["embedded", "Embedded"],
    ["passed_filters", "Passed filters"],
    ["retrieved", "Retrieved"],
    ["reranked", "Reranked"],
    ["judged", "Judged"],
    ["strong", "Strong"],
    ["possible", "Possible"],
  ];
  return steps
    .filter(([key]) => typeof funnel[key] === "number")
    .map(([key, name]) => ({ name, value: funnel[key] as number }));
}

/** The collection half of a run: boards polled (and skipped by tier), feeds, discoveries. */
export function collectionStats(stats: CollectionStats | undefined): { name: string; value: number }[] {
  if (!stats) return [];
  const items: [keyof CollectionStats, string][] = [
    ["companies_polled", "Boards polled"],
    ["companies_not_due", "Not due (tier)"],
    ["feeds_polled", "Feeds"],
    ["new", "New jobs"],
    ["boards_discovered", "Boards found"],
    ["failures", "Failures"],
  ];
  return items
    .filter(([key]) => typeof stats[key] === "number")
    .map(([key, name]) => ({ name, value: stats[key] as number }));
}

export const ATS_NAMES: Record<string, string> = {
  greenhouse: "Greenhouse",
  lever: "Lever",
  ashby: "Ashby",
  workday: "Workday",
  smartrecruiters: "SmartRecruiters",
  workable: "Workable",
  custom: "Careers page",
};

export const TIER_NAMES: Record<number, string> = { 1: "every run", 2: "daily", 3: "weekly" };

/** Score weights must add up to 1: when one slider moves, rescale the others. */
export function rebalance<W extends Record<string, number>>(
  weights: W,
  changed: keyof W,
  value: number,
): W {
  const clamped = Math.min(1, Math.max(0, value));
  const others = (Object.keys(weights) as (keyof W)[]).filter((k) => k !== changed);
  const rest = others.reduce((sum, k) => sum + weights[k], 0);
  const out: Record<keyof W, number> = { ...weights };
  let sum = 0;
  for (const k of others) {
    const scaled = rest > 0 ? (weights[k] / rest) * (1 - clamped) : (1 - clamped) / others.length;
    out[k] = Math.round(scaled * 100) / 100;
    sum += out[k];
  }
  // Any rounding leftover goes on the changed weight, so the total is exactly 1.
  out[changed] = Math.round((1 - sum) * 100) / 100;
  return out as W;
}

/** Split a comma-separated input into trimmed, non-empty items. */
export function splitList(text: string): string[] {
  return text
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
}

export const FEEDBACK_REASONS = [
  ["too_senior", "Too senior"],
  ["not_interested_field", "Not my field"],
  ["company", "Company"],
  ["location", "Location"],
  ["other", "Other"],
] as const;
