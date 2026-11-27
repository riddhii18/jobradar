import { Link } from "react-router-dom";
import { age, badges, salary, scorePercent, scoreTone } from "../lib/format";
import type { FeedItem } from "../lib/types";
import { JobActions } from "./JobActions";
import { Card, Chip } from "./ui";

export function ScoreChip({ score }: { score: number | null }) {
  const pct = scorePercent(score);
  const tone = scoreTone(pct);
  const colors = {
    green: "bg-emerald-600",
    blue: "bg-sky-600",
    gray: "bg-slate-500",
  } as Record<string, string>;
  return (
    <div
      className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-xl text-base font-bold text-white ${colors[tone] ?? "bg-slate-500"}`}
      title="Final score"
    >
      {pct ?? "–"}
    </div>
  );
}

export function JobCard({ item, onChange }: { item: FeedItem; onChange: (i: FeedItem) => void }) {
  const { job, match } = item;
  const llm = match.llm_result;
  const pay = salary(job.salary_min, job.salary_max, job.salary_currency);
  return (
    <Card>
      <div className="flex gap-3">
        <ScoreChip score={match.final_score} />
        <div className="min-w-0 flex-1">
          <Link to={`/jobs/${job.id}`} state={item} className="block">
            <h2 className="font-semibold leading-snug">{job.title}</h2>
            <p className="text-sm text-slate-600 dark:text-slate-400">
              {job.company_name}
              {job.location && ` · ${job.location}`}
              {job.remote && " · Remote"}
              {` · ${age(job.posted_at ?? job.first_seen_at)}`}
              {pay && ` · ${pay}`}
            </p>
          </Link>
          <div className="mt-1.5 flex flex-wrap gap-1">
            {badges(item).map((b) => (
              <Chip key={b.text} tone={b.tone}>
                {b.text}
              </Chip>
            ))}
            {match.explore_role && <Chip>via {match.explore_role}</Chip>}
          </div>
        </div>
      </div>

      {match.filter_reason && (
        <p className="mt-2 text-sm text-rose-700 dark:text-rose-300">
          {match.label === "hidden" ? "Hidden: " : "Lowered: "}
          {match.filter_reason}
        </p>
      )}

      {llm && (
        <>
          <ul className="mt-2 list-disc space-y-0.5 pl-5 text-sm text-slate-700 dark:text-slate-300">
            {llm.reasons.slice(0, 3).map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
          <SkillList matched={llm.matched_skills} missing={llm.missing_skills} limit={6} />
        </>
      )}

      <JobActions item={item} onChange={onChange} />
    </Card>
  );
}

export function SkillList({
  matched,
  missing,
  limit,
}: {
  matched: string[];
  missing: string[];
  limit?: number;
}) {
  const cut = (xs: string[]) => (limit ? xs.slice(0, limit) : xs);
  if (matched.length === 0 && missing.length === 0) return null;
  return (
    <div className="mt-2 flex flex-wrap gap-1 text-xs">
      {cut(matched).map((s) => (
        <Chip key={`m-${s}`} tone="green">
          ✓ {s}
        </Chip>
      ))}
      {cut(missing).map((s) => (
        <Chip key={`x-${s}`} tone="amber">
          ✗ {s}
        </Chip>
      ))}
    </div>
  );
}
