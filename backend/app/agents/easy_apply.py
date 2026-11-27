"""Easy-Apply helpers for the LinkedIn to-do tab: text I can copy into LinkedIn myself.

The app never automates LinkedIn. It only prepares answers; I open the job and apply.

Two kinds of answers:
- Facts (work authorization, sponsorship, start date, years of experience, relocation)
  come straight from my settings and resume in code, so they can't be made up.
- Language (a 2-3 sentence "why I'm a fit" blurb, and years with the job's main skills)
  comes from the LLM, through the adapter, validated by `EasyApplyLLM`. It is generated
  once per (resume version, job) and cached in `linkedin_helpers`.
"""

import json
from datetime import date

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.organizer import normalize_city
from app.db import utcnow
from app.llm import complete_structured
from app.models import Job, LinkedInHelper, Resume
from app.profile import CandidateProfile
from app.schemas import DealBreakers

MAX_JOB_CHARS = 5000


class SkillYears(BaseModel):
    skill: str = Field(min_length=1, max_length=80)
    years: float = Field(ge=0, le=40)


class EasyApplyLLM(BaseModel):
    """What the LLM writes. Everything else is computed."""

    why_fit: str = Field(
        min_length=40, max_length=700, description="2-3 sentences, first person, specific"
    )
    skill_years: list[SkillYears] = Field(
        default_factory=list,
        max_length=6,
        description="Years of hands-on experience with the job's main skills, from the profile",
    )


class Answer(BaseModel):
    question: str
    answer: str


class EasyApplyHelp(BaseModel):
    why_fit: str
    answers: list[Answer]


INSTRUCTIONS = """You help a candidate apply to one job on LinkedIn (they apply themselves).
Write from the candidate's point of view, using only the profile and job below. Rules:
- why_fit: 2-3 sentences in the first person, naming 2-3 concrete matches between their
  experience/projects and the job. No clichés, no claims the profile doesn't support.
- skill_years: for up to 6 main skills the job asks for that appear in the profile, the
  years of hands-on use (internships and projects count, be conservative; 0.5 steps).
  Leave out skills the candidate doesn't have."""


def grad_date(profile: CandidateProfile) -> str | None:
    dates = [e.grad_date for e in profile.education if e.grad_date]
    return max(dates) if dates else None


def start_answer(profile: CandidateProfile, today: date) -> str:
    grad = grad_date(profile)
    if grad:
        year, _, month = grad.partition("-")
        month_num = int(month or 5)
        if (int(year), month_num) >= (today.year, today.month):
            month_name = date(int(year), month_num, 1).strftime("%B %Y")
            return f"After I graduate in {month_name}; I can start the following month."
    return "Within 2 weeks of an offer."


def relocation_answer(job: Job, rules: DealBreakers) -> str:
    loc = rules.location
    if job.remote:
        return "Not needed: the role is remote."
    city = normalize_city(job.location)
    if not loc.locations or any(
        city and (city in p.lower() or normalize_city(p) == city) for p in loc.locations
    ):
        return "Yes."
    return "Yes, I'm open to relocating for the right role."


def fact_answers(
    profile: CandidateProfile, rules: DealBreakers, job: Job, today: date
) -> list[Answer]:
    sponsor = rules.sponsorship.needs_sponsorship
    years = profile.total_years_experience
    return [
        Answer(
            question="Are you legally authorized to work in this country?",
            answer="Yes."
            if not sponsor
            else "Check your visa: yes if you can work now (e.g. on OPT), with sponsorship later.",
        ),
        Answer(
            question="Will you now or in the future require visa sponsorship?",
            answer="Yes." if sponsor else "No.",
        ),
        Answer(question="When can you start?", answer=start_answer(profile, today)),
        Answer(
            question="How many years of relevant experience do you have?",
            answer=f"{years:g} (including internships and research).",
        ),
        Answer(
            question=f"Are you willing to relocate to {job.location or 'this location'}?",
            answer=relocation_answer(job, rules),
        ),
    ]


def cached(db: Session, resume_id: int, job_id: int) -> EasyApplyLLM | None:
    row = db.scalar(
        select(LinkedInHelper).where(
            LinkedInHelper.resume_id == resume_id, LinkedInHelper.job_id == job_id
        )
    )
    return EasyApplyLLM.model_validate(row.result) if row else None


def clear(db: Session, job_id: int) -> None:
    """The job's description changed (pasted in full): the blurb is regenerated next time."""
    for row in db.scalars(select(LinkedInHelper).where(LinkedInHelper.job_id == job_id)):
        db.delete(row)


def generate(db: Session, resume: Resume, profile: CandidateProfile, job: Job) -> EasyApplyLLM:
    """Cached, else one LLM call (raises BudgetExceeded / LLMError). Commits."""
    hit = cached(db, resume.id, job.id)
    if hit is not None:
        return hit
    job_text = (
        f"Title: {job.title}\nCompany: {job.company_name}\nLocation: {job.location}\n"
        f"Description:\n{job.description[:MAX_JOB_CHARS]}"
    )
    result = complete_structured(
        db,
        purpose="easy_apply",
        instructions=f"{INSTRUCTIONS}\n\nCandidate profile:\n{json.dumps(profile.model_dump())}",
        user_input=job_text,
        schema=EasyApplyLLM,
    )
    db.add(LinkedInHelper(resume_id=resume.id, job_id=job.id, result=result.model_dump()))
    db.commit()
    return result


def assemble(
    llm: EasyApplyLLM, profile: CandidateProfile, rules: DealBreakers, job: Job
) -> EasyApplyHelp:
    answers = fact_answers(profile, rules, job, utcnow().date())
    answers += [
        Answer(
            question=f"How many years of experience do you have with {s.skill}?",
            answer=f"{s.years:g}",
        )
        for s in llm.skill_years
    ]
    return EasyApplyHelp(why_fit=llm.why_fit, answers=answers)
