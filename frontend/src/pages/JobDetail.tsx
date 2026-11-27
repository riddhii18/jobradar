import { useEffect, useState } from "react";
import { Link, useLocation, useParams } from "react-router-dom";
import { api } from "../lib/api";
import { useApi } from "../lib/hooks";
import { age, badges, salary } from "../lib/format";
import type { FeedItem, JobDetail as Job } from "../lib/types";
import { JobActions } from "../components/JobActions";
import { ScoreChip, SkillList } from "../components/JobCard";
import { Card, Chip, ErrorBox, Spinner } from "../components/ui";

function score(v: number | null) {
  return v === null ? "–" : String(Math.round(v)); // 0..100 scales
}

export default function JobDetail() {
  const { id } = useParams();
  const location = useLocation();
  // The feed passes its item along; a fresh page load fetches it.
  const [item, setItem] = useState<FeedItem | null>((location.state as FeedItem | null) ?? null);
  const [matchError, setMatchError] = useState<string | null>(null);
  const job = useApi<Job>(`/api/jobs/${id}`);

  useEffect(() => {
    api<FeedItem>(`/api/feed/${id}`)
      .then(setItem)
      .catch((e: Error) => setMatchError(e.message));
  }, [id]);

  if (job.error) return <ErrorBox message={job.error} />;
  if (!job.data) return <Spinner />;
  const j = job.data;
  const llm = item?.match.llm_result;
  const pay = salary(j.salary_min, j.salary_max, j.salary_currency);

  return (
    <article className="space-y-3">
      <Link to="/" className="text-sm text-sky-600 dark:text-sky-400">
        ← Feed
      </Link>
      <Card>
        <div className="flex gap-3">
          {item && <ScoreChip score={item.match.final_score} />}
          <div>
            <h1 className="text-xl font-bold leading-snug">{j.title}</h1>
            <p className="text-sm text-slate-600 dark:text-slate-400">
              {j.company_name}
              {j.location && ` · ${j.location}`}
              {j.remote && " · Remote"}
              {` · ${age(j.posted_at ?? j.first_seen_at)} ago`}
              {pay && ` · ${pay}`}
            </p>
            {item && (
              <div className="mt-1.5 flex flex-wrap gap-1">
                {badges(item).map((b) => (
                  <Chip key={b.text} tone={b.tone}>
                    {b.text}
                  </Chip>
                ))}
                <Chip>{j.source}</Chip>
              </div>
            )}
          </div>
        </div>
        {item && <JobActions item={item} onChange={setItem} />}
        {!item && matchError && <p className="mt-2 text-sm text-slate-500">{matchError}</p>}
      </Card>

      {item && (
        <Card>
          <h2 className="mb-2 font-semibold">Why this job</h2>
          {item.match.filter_reason && (
            <p className="mb-2 text-sm text-rose-700 dark:text-rose-300">
              Deal-breaker: {item.match.filter_reason}
            </p>
          )}
          {llm ? (
            <>
              <ul className="list-disc space-y-1 pl-5 text-sm">
                {llm.reasons.map((r) => (
                  <li key={r}>{r}</li>
                ))}
              </ul>
              <p className="mt-2 text-xs text-slate-500">
                AI score {llm.match_score} · level fit {llm.level_fit.replace("_", " ")} · visa{" "}
                {llm.sponsorship.replace("_", " ")}
              </p>
              <SkillList matched={llm.matched_skills} missing={llm.missing_skills} />
            </>
          ) : (
            <p className="text-sm text-slate-500">Not judged by the AI (ranked by retrieval only).</p>
          )}
          <p className="mt-2 text-xs text-slate-500">
            Retrieval {score(item.match.retrieval_score)} · rerank {score(item.match.rerank_score)} ·
            taste {score(item.match.taste_score)}
          </p>
        </Card>
      )}

      <Card>
        <h2 className="mb-2 font-semibold">Description</h2>
        <div className="text-sm leading-relaxed whitespace-pre-line text-slate-700 dark:text-slate-300">
          {j.description}
        </div>
      </Card>
    </article>
  );
}
