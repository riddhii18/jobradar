"""The Matcher agent: runs after the collectors, once per run.

    embed new/changed jobs
      -> filters (every active job)        -> hidden jobs keep their reason
      -> hybrid retrieval (top-K ~200)
      -> cross-encoder rerank -> 50 picks  (~40 by rank + ~10 exploration)
      -> LLM judge on the picks            (cached, stops at the spend cap)
      -> taste + final score + label

Each stage is recorded as an `agent_runs` row, and the funnel counts go into the run's
stats, so the Runs page can show where jobs drop out. Scores live in `matches`, one row per
(resume version, job).

Cheaper re-runs: `refilter` (settings changed: filters + scores, no models) and `rescore`
(new feedback: taste + final scores of the ranked jobs only).
"""

import logging
import time
from collections import Counter
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import embeddings
from app.agents import job_embedder, learning, resolver
from app.agents.matcher import filters, judge, rerank, taste
from app.agents.matcher.final import final_score, freshness, label
from app.agents.matcher.retrieval import (
    DEFAULT_TOP_K,
    Candidate,
    profile_skills,
    retrieve,
    skill_overlap,
)
from app.db import SessionLocal, utcnow
from app.models import AgentRun, Job, Match, Resume, Run
from app.preferences import get_or_create
from app.profile import CandidateProfile, apply_overrides, profile_text
from app.schemas import DealBreakers, MatchMode, ScoreWeights

log = logging.getLogger(__name__)

BATCH = 1000
MAX_QUERY_CHARS = 2000


@dataclass
class Context:
    resume: Resume
    profile: CandidateProfile
    rules: DealBreakers
    mode: MatchMode
    weights: ScoreWeights
    skills: set[str]


def active_resume(db: Session, user_id: int) -> Resume | None:
    return db.scalar(
        select(Resume).where(Resume.user_id == user_id, Resume.is_active, Resume.status == "parsed")
    )


def load_context(db: Session, resume: Resume) -> Context:
    profile = apply_overrides(resume.parsed_profile or {}, resume.overrides or {})
    row = get_or_create(db, resume.user_id)
    weights, _ = learning.active_weights(db, row)  # hand-set, or learned when switched on
    return Context(
        resume=resume,
        profile=profile,
        rules=DealBreakers.model_validate(row.deal_breakers),
        mode=row.mode,  # type: ignore[arg-type]
        weights=weights,
        skills=profile_skills(profile),
    )


class Stage:
    """Records one pipeline stage as an agent_runs row (when part of a run)."""

    def __init__(self, db: Session, run_id: int | None, agent: str, target: str) -> None:
        self.db, self.run_id = db, run_id
        self.row: AgentRun | None = None
        self.started = time.perf_counter()
        if run_id is not None:
            self.row = AgentRun(run_id=run_id, agent=agent, target=target, status="running")
            db.add(self.row)
            db.commit()

    def done(self, items_in: int, items_out: int, **stats: Any) -> None:
        if self.row is None:
            return
        self.row.status = "succeeded"
        self.row.items_in, self.row.items_out = items_in, items_out
        self.row.stats = stats
        self.row.duration_ms = int((time.perf_counter() - self.started) * 1000)
        self.db.commit()


# ---------- stages ----------


def _active_job_ids(db: Session) -> list[int]:
    # Duplicates, and LinkedIn copies resolved to the ATS posting, are matched via the original.
    canonical = (Job.duplicate_of_id.is_(None), Job.resolved_job_id.is_(None))
    query = select(Job.id).where(Job.active, *canonical).order_by(Job.id)
    return list(db.scalars(query))


def job_facts(job: Job) -> filters.JobFacts:
    return filters.JobFacts(
        title=job.title,
        company_name=job.company_name,
        description=job.description,
        location=job.location,
        remote=job.remote,
        employment_type=job.employment_type,
    )


def linkedin_only_ids(db: Session) -> set[int]:
    """LinkedIn jobs not found on any company board: they always get a score, because the
    LinkedIn to-do tab ranks them (there are only a few)."""
    return set(db.scalars(select(Job.id).where(Job.active, Job.resolution == "linkedin_only")))


def apply_filters(db: Session, ctx: Context) -> tuple[dict[int, Match], dict[int, Candidate], int]:
    """Run the deal-breakers over every active job and save the result on its match row.

    Returns all match rows of this resume, the candidates that passed, and how many active
    jobs were checked.
    """
    rows = {m.job_id: m for m in db.scalars(select(Match).where(Match.resume_id == ctx.resume.id))}
    candidates: dict[int, Candidate] = {}
    years = ctx.profile.total_years_experience
    ids = _active_job_ids(db)
    for start in range(0, len(ids), BATCH):
        for job in db.scalars(select(Job).where(Job.id.in_(ids[start : start + BATCH]))):
            result = filters.check(job_facts(job), ctx.rules, ctx.mode, years)
            row = rows.get(job.id)
            if row is None:
                row = Match(
                    resume_id=ctx.resume.id,
                    job_id=job.id,
                    is_stretch=False,
                    is_ai_pick=False,
                    is_explore=False,
                )
                db.add(row)
                rows[job.id] = row
            row.filter_result = "hidden" if result.hidden else "pass"
            row.filter_reason = result.reason
            row.filter_penalty = result.penalty
            row.is_stretch = result.stretch
            if not result.hidden:
                overlap, matched = skill_overlap(ctx.skills, f"{job.title}\n{job.description}")
                candidates[job.id] = Candidate(job.id, overlap, matched)
        db.commit()
    return rows, candidates, len(ids)


def set_retrieval(row: Match, cand: Candidate | None) -> None:
    """The hybrid retrieval score and its three parts (each 0-100), or None."""
    row.retrieval_score = round(cand.retrieval, 2) if cand else None
    row.keyword_score = round(100 * cand.keyword, 2) if cand else None
    row.semantic_score = round(100 * cand.semantic, 2) if cand else None
    row.skill_score = round(100 * cand.skill_overlap, 2) if cand else None


def score_row(row: Match, job: Job | None, ctx: Context, taste_profile: taste.TasteProfile) -> None:
    """Taste, final score, label and flags for one match row. Only jobs in the current
    top-K (they have a rerank score) get a final score; hidden jobs get label "hidden"."""
    hidden = row.filter_result == "hidden"
    ranked = row.rerank_score is not None and not hidden and job is not None
    if not ranked:
        row.final_score = None
        row.label = label(None, hidden)
        row.is_ai_pick = False
        return
    llm = row.llm_result or {}
    row.is_ai_pick = bool(llm.get("ai_pick"))
    row.taste_score = taste.score(
        taste_profile, job.embedding, **taste.job_keys(job), stretch=row.is_stretch
    )
    row.final_score = final_score(
        ctx.weights,
        ai=llm.get("match_score"),
        retrieval=row.rerank_score,
        freshness_=freshness(job.posted_at or job.first_seen_at),
        taste=row.taste_score,
        penalty=row.filter_penalty or 0.0,
    )
    row.label = label(row.final_score, hidden)


def score_rows(db: Session, ctx: Context, rows: list[Match]) -> Counter:
    taste_profile = taste.load(db, ctx.resume.embedding)
    ranked_ids = [r.job_id for r in rows if r.rerank_score is not None]
    jobs: dict[int, Job] = {}
    for start in range(0, len(ranked_ids), BATCH):
        chunk = ranked_ids[start : start + BATCH]
        jobs.update({j.id: j for j in db.scalars(select(Job).where(Job.id.in_(chunk)))})
    labels: Counter = Counter()
    for row in rows:
        score_row(row, jobs.get(row.job_id), ctx, taste_profile)
        labels[row.label or "unranked"] += 1  # unranked = passed filters, not in the top 200
    db.commit()
    return labels


def match_resume(db: Session, resume: Resume, run_id: int | None = None) -> dict[str, int]:
    """The full pipeline for one resume version. Returns the funnel counts."""
    ctx = load_context(db, resume)
    target = f"resume v{resume.version}"

    stage = Stage(db, run_id, "matcher.filters", target)
    rows, candidates, checked = apply_filters(db, ctx)
    stage.done(checked, len(candidates), hidden=checked - len(candidates))

    stage = Stage(db, run_id, "matcher.retrieval", target)
    top = retrieve(db, candidates, ctx.profile, resume.embedding, DEFAULT_TOP_K)
    top_ids = {c.job_id for c in top}
    for job_id in sorted(linkedin_only_ids(db) & candidates.keys() - top_ids):
        top.append(candidates[job_id])  # scored even outside the top-K (see linkedin_only_ids)
        top_ids.add(job_id)
    for job_id, row in rows.items():
        cand = candidates.get(job_id)
        set_retrieval(row, cand)
        if job_id not in top_ids:
            row.rerank_score = None
        row.is_explore, row.explore_role = False, None
    db.commit()
    stage.done(len(candidates), len(top))

    stage = Stage(db, run_id, "matcher.rerank", target)
    jobs = {j.id: j for j in db.scalars(select(Job).where(Job.id.in_(top_ids)))} if top else {}
    query = profile_text(ctx.profile)[:MAX_QUERY_CHARS]
    scores = rerank.score_pairs(query, [job_embedder.job_text(jobs[c.job_id]) for c in top])
    for cand, s in zip(top, scores, strict=True):
        cand.rerank = s
        rows[cand.job_id].rerank_score = round(s, 2)
    top.sort(key=lambda c: (-(c.rerank or 0), c.job_id))
    titles = {job_id: job.title for job_id, job in jobs.items()}
    picks = rerank.select_for_judging(top, titles, ctx.profile.related_roles, ctx.mode)
    for pick in picks:
        row = rows[pick.candidate.job_id]
        row.is_explore, row.explore_role = pick.explore, pick.explore_role
    db.commit()
    explore = sum(p.explore for p in picks)
    stage.done(len(top), len(picks), explore=explore)

    stage = Stage(db, run_id, "matcher.judge", target)
    pick_jobs = [jobs[p.candidate.job_id] for p in picks]
    results, jstats = judge.judge_jobs(db, resume.id, ctx.profile, pick_jobs)
    for job in jobs.values():  # earlier judgements of other top-K jobs are free to reuse
        judgement = results.get(job.id) or judge.cached(db, resume.id, job.dedupe_hash)
        rows[job.id].llm_result = judgement.model_dump() if judgement else None
    db.commit()
    stage.done(
        len(picks),
        len(results),
        from_cache=jstats.from_cache,
        llm_calls=jstats.called,
        failed=jstats.failed,
        skipped_budget=jstats.skipped_budget,
    )

    stage = Stage(db, run_id, "matcher.score", target)
    labels = score_rows(db, ctx, list(rows.values()))
    stage.done(len(top), labels["strong"] + labels["possible"], **dict(labels))

    return {
        "fetched": checked,
        "passed_filters": len(candidates),
        "hidden": checked - len(candidates),
        "retrieved": len(top),
        "reranked": len(picks),
        "judged": len(results),
        "llm_calls": jstats.called,
        "judge_skipped_budget": jstats.skipped_budget,
        "strong": labels["strong"],
        "possible": labels["possible"],
    }


def _parsed_resumes(db: Session) -> list[Resume]:
    query = select(Resume).where(Resume.is_active, Resume.status == "parsed")
    return [r for r in db.scalars(query) if r.embedding is not None]


def match_all(db: Session, run_id: int | None) -> dict[str, Any]:
    stage = Stage(db, run_id, "job_resolver", "linkedin")
    resolved = resolver.resolve_pending(db)
    stage.done(resolved.checked, resolved.matched, **resolved.as_dict())

    stage = Stage(db, run_id, "job_embedder", "jobs")
    embedded = job_embedder.embed_pending(db)
    stage.done(embedded, embedded)

    resumes = _parsed_resumes(db)
    if not resumes:
        return {"embedded": embedded, "skipped": "no parsed resume yet"}
    total: Counter = Counter()
    for resume in resumes:
        total.update(match_resume(db, resume, run_id))
    return {"embedded": embedded, **dict(total)}


def match_run(run_id: int) -> None:
    """Celery task body: match after collection, then finish the run."""
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        if run is None or run.status != "matching":
            return
        try:
            funnel = match_all(db, run_id)
            run = db.get(Run, run_id)
            run.stats = {**(run.stats or {}), "funnel": funnel}
            run.status = "succeeded"
        except Exception as exc:
            log.exception("matching failed for run %s", run_id)
            db.rollback()
            running = db.scalars(
                select(AgentRun).where(AgentRun.run_id == run_id, AgentRun.status == "running")
            )
            for agent_run in running:
                agent_run.status = "failed"
                agent_run.error = f"{type(exc).__name__}: {exc}"[:2000]
            run = db.get(Run, run_id)
            run.status = "failed"
            run.error = f"matching failed: {type(exc).__name__}: {exc}"[:2000]
        run.finished_at = utcnow()
        db.commit()


def refilter(db: Session, user_id: int) -> None:
    """Settings changed: re-check deal-breakers and recompute scores. No models run."""
    resume = active_resume(db, user_id)
    if resume is None or resume.embedding is None:
        return
    ctx = load_context(db, resume)
    rows, _, _ = apply_filters(db, ctx)
    score_rows(db, ctx, list(rows.values()))


def rescore(db: Session, user_id: int) -> None:
    """Feedback changed the taste profile: recompute the ranked jobs' scores."""
    resume = active_resume(db, user_id)
    if resume is None or resume.embedding is None:
        return
    ctx = load_context(db, resume)
    rows = db.scalars(
        select(Match).where(Match.resume_id == resume.id, Match.rerank_score.is_not(None))
    ).all()
    score_rows(db, ctx, list(rows))


def score_one(db: Session, user_id: int, job: Job) -> Match | None:
    """Score one job now, every stage, e.g. after I pasted a LinkedIn job's full description.

    Retrieval for a single job has nothing to rank against, so its keyword part counts as
    a full match; the final score uses the rerank score anyway. Commits.
    """
    resume = active_resume(db, user_id)
    if resume is None or resume.embedding is None:
        return None
    ctx = load_context(db, resume)
    if job.embedding is None:
        job.embedding = embeddings.embed_many([job_embedder.job_text(job)])[0]
    row = db.scalar(select(Match).where(Match.resume_id == resume.id, Match.job_id == job.id))
    if row is None:
        row = Match(resume_id=resume.id, job_id=job.id, is_ai_pick=False, is_explore=False)
        db.add(row)
    result = filters.check(job_facts(job), ctx.rules, ctx.mode, ctx.profile.total_years_experience)
    row.filter_result = "hidden" if result.hidden else "pass"
    row.filter_reason, row.filter_penalty = result.reason, result.penalty
    row.is_stretch = result.stretch
    if not result.hidden:
        overlap, matched = skill_overlap(ctx.skills, f"{job.title}\n{job.description}")
        cand = Candidate(job.id, overlap, matched)
        retrieve(db, {job.id: cand}, ctx.profile, resume.embedding)
        set_retrieval(row, cand)
        query = profile_text(ctx.profile)[:MAX_QUERY_CHARS]
        row.rerank_score = round(rerank.score_pairs(query, [job_embedder.job_text(job)])[0], 2)
        results, _ = judge.judge_jobs(db, resume.id, ctx.profile, [job])
        judgement = results.get(job.id)
        row.llm_result = judgement.model_dump() if judgement else None
    score_row(row, job, ctx, taste.load(db, resume.embedding))
    db.commit()
    return row
