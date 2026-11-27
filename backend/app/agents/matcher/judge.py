"""Stage 4: the LLM judge. Reads the profile and one job, returns a validated MatchJudgement.

- Goes through the M2 adapter (spend cap, fallback model, every call logged).
- The system prompt is the same for every job in a run: fixed instructions + my profile.
  Providers that support prompt caching reuse that prefix, so each call mostly pays for
  the job text only.
- Results are cached per (resume version, job dedupe hash): a job is judged once per
  resume version, and duplicate copies of a job share the answer.
- When the monthly budget is hit, judging stops for this run and jobs keep their
  retrieval/rerank scores (the final score renormalises without the AI part).
"""

import json
import logging
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.llm import BudgetExceeded, LLMError, complete_structured
from app.models import Job, JudgeCache
from app.profile import CandidateProfile

log = logging.getLogger(__name__)

MAX_JOB_CHARS = 6000


class MatchJudgement(BaseModel):
    match_score: int = Field(ge=0, le=100, description="How well the candidate fits, 0-100")
    recommendation: Literal["strong", "possible", "skip"]
    level_fit: Literal["good", "stretch", "too_senior", "too_junior"]
    matched_skills: list[str] = Field(default_factory=list)
    missing_skills: list[str] = Field(default_factory=list)
    sponsorship: Literal["offered", "not_offered", "unknown"] = "unknown"
    reasons: list[str] = Field(min_length=2, max_length=4, description="Short, specific")
    ai_pick: bool = Field(
        description="True if this is outside the candidate's target roles but their "
        "skills transfer well, so it is worth a look"
    )


INSTRUCTIONS = """You are a careful job-matching assistant for one candidate.
Judge how well the job below fits the candidate profile. Rules:
- Base everything on the profile and the posting; never invent experience.
- match_score: 85+ = clearly qualified and on target; 60-84 = good fit with gaps;
  below 60 = weak fit. Be calibrated, not generous.
- level_fit: compare the experience the job asks for with the candidate's real years.
  "stretch" means up to ~2 years above; "too_senior" beyond that.
- matched_skills / missing_skills: concrete skills from the posting.
- sponsorship: what the posting says about visa sponsorship.
- reasons: 2-4 short, specific sentences a candidate would find useful.
- ai_pick: true only for roles outside the candidate's target roles where their skills
  transfer well."""


def system_prompt(profile: CandidateProfile) -> str:
    """Stable prefix: identical for every job judged against this resume version."""
    return f"{INSTRUCTIONS}\n\nCandidate profile:\n{json.dumps(profile.model_dump())}"


def job_prompt(job: Job) -> str:
    parts = [
        f"Title: {job.title}",
        f"Company: {job.company_name}",
        f"Location: {job.location or 'not stated'}",
        f"Employment type: {job.employment_type or 'not stated'}",
        "Description:",
        job.description[:MAX_JOB_CHARS],
    ]
    return "\n".join(parts)


def cached(db: Session, resume_id: int, dedupe_hash: str) -> MatchJudgement | None:
    row = db.scalar(
        select(JudgeCache).where(
            JudgeCache.resume_id == resume_id, JudgeCache.dedupe_hash == dedupe_hash
        )
    )
    return MatchJudgement.model_validate(row.result) if row else None


@dataclass
class JudgeStats:
    from_cache: int = 0
    called: int = 0
    failed: int = 0
    skipped_budget: int = 0


def judge_jobs(
    db: Session, resume_id: int, profile: CandidateProfile, jobs: list[Job]
) -> tuple[dict[int, MatchJudgement], JudgeStats]:
    """Judge each job (cache first). Returns {job_id: judgement} for those that got one."""
    stats = JudgeStats()
    results: dict[int, MatchJudgement] = {}
    prompt = system_prompt(profile)
    budget_hit = False
    for job in jobs:
        hit = cached(db, resume_id, job.dedupe_hash)
        if hit is not None:
            results[job.id] = hit
            stats.from_cache += 1
            continue
        if budget_hit:
            stats.skipped_budget += 1
            continue
        try:
            judgement = complete_structured(
                db,
                purpose="match_judge",
                instructions=prompt,
                user_input=job_prompt(job),
                schema=MatchJudgement,
            )
        except BudgetExceeded:
            log.info("LLM budget reached; judging stops, retrieval/rerank scores are kept")
            budget_hit = True
            stats.skipped_budget += 1
            continue
        except LLMError as exc:  # one bad answer doesn't stop the run
            log.warning("judge failed for job %s: %s", job.id, exc)
            stats.failed += 1
            continue
        stats.called += 1
        results[job.id] = judgement
        db.add(
            JudgeCache(
                resume_id=resume_id, dedupe_hash=job.dedupe_hash, result=judgement.model_dump()
            )
        )
        db.commit()
    return results, stats
