from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents import easy_apply, linkedin_reader
from app.agents.matcher import pipeline
from app.agents.organizer import LINKEDIN_SOURCES, apply_fields
from app.api.deps import DB, CurrentUser
from app.llm import BudgetExceeded, LLMError
from app.models import Job, JobStatus, JudgeCache, Match, User
from app.schemas import JobDetail, JobStatusOut, LinkedInIn, LinkedInOut, MatchOut

router = APIRouter(prefix="/api/linkedin", tags=["linkedin"])


@router.post("", response_model=LinkedInOut, status_code=status.HTTP_201_CREATED)
def submit_linkedin_job(body: LinkedInIn, db: DB, _: CurrentUser):
    """Save a LinkedIn job from its link + the pasted job text (the Apple Shortcut calls this).

    The link is only parsed for its job id; it is never fetched. This runs inline (not on
    the queue) so the Shortcut can show "Saved: <title> at <company>" straight away.
    """
    try:
        linkedin_reader.linkedin_job_id(body.url)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    try:
        job, extracted = linkedin_reader.read(db, body.url, body.text)
    except BudgetExceeded as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    except LLMError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "Couldn't read the job text, try again later"
        ) from exc
    return LinkedInOut(job=JobDetail.model_validate(job), requirements=extracted.requirements)


# ---------- LinkedIn to-do tab ----------


class TodoItem(BaseModel):
    """A LinkedIn job not found on any company board: I apply on LinkedIn myself."""

    job: JobDetail
    match: MatchOut | None
    score: float | None  # final score, or the retrieval score until it is ranked
    provisional: bool  # scored from an alert snippet, or not ranked yet
    status: JobStatusOut | None
    helper: easy_apply.EasyApplyHelp | None  # prepared answers, once generated


class DescriptionIn(BaseModel):
    text: str = Field(min_length=50, max_length=50_000)


def _todo_item(db: Session, user: User, job: Job) -> TodoItem:
    resume = pipeline.active_resume(db, user.id)
    match = None
    helper = None
    if resume is not None:
        match = db.scalar(select(Match).where(Match.resume_id == resume.id, Match.job_id == job.id))
        llm = easy_apply.cached(db, resume.id, job.id)
        if llm is not None:
            ctx = pipeline.load_context(db, resume)
            helper = easy_apply.assemble(llm, ctx.profile, ctx.rules, job)
    st = db.scalar(select(JobStatus).where(JobStatus.job_id == job.id))
    score = None
    if match is not None and match.filter_result != "hidden":
        score = match.final_score if match.final_score is not None else match.retrieval_score
    return TodoItem(
        job=JobDetail.model_validate(job),
        match=match and MatchOut.model_validate(match),
        score=score,
        provisional=job.snippet_only or match is None or match.final_score is None,
        status=st and JobStatusOut.model_validate(st),
        helper=helper,
    )


def _todo_job(db: Session, job_id: int) -> Job:
    job = db.get(Job, job_id)
    if job is None or job.source not in LINKEDIN_SOURCES:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not a LinkedIn job")
    return job


@router.get("/todo", response_model=list[TodoItem])
def todo(db: DB, user: CurrentUser, show_applied: bool = False):
    """LinkedIn-only jobs, best score first. Hidden ones (by me) are left out, applied ones
    too unless `show_applied`."""
    jobs = db.scalars(select(Job).where(Job.active, Job.resolution == "linkedin_only")).all()
    items = [_todo_item(db, user, job) for job in jobs]
    skip = {"hidden"} if show_applied else {"hidden", "applied"}
    items = [i for i in items if not (i.status and i.status.status in skip)]
    items = [i for i in items if not (i.match and i.match.label == "hidden")]
    items.sort(key=lambda i: (i.score is None, -(i.score or 0), -i.job.id))
    return items


@router.post("/todo/{job_id}/helper", response_model=easy_apply.EasyApplyHelp)
def prepare_helper(job_id: int, db: DB, user: CurrentUser):
    """Easy-Apply answers for one job: generated on first use (one LLM call), then cached."""
    job = _todo_job(db, job_id)
    resume = pipeline.active_resume(db, user.id)
    if resume is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Upload a resume first")
    ctx = pipeline.load_context(db, resume)
    try:
        llm = easy_apply.generate(db, resume, ctx.profile, job)
    except BudgetExceeded as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    except LLMError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Couldn't prepare answers") from exc
    return easy_apply.assemble(llm, ctx.profile, ctx.rules, job)


@router.post("/todo/{job_id}/description", response_model=TodoItem)
def paste_description(job_id: int, body: DescriptionIn, db: DB, user: CurrentUser):
    """I pasted the job's full text from LinkedIn: store it and score the job again.

    No extraction call: the judge reads the pasted text directly. The old judgement (made
    from the snippet) and the prepared answers are dropped first, so both are redone.
    """
    job = _todo_job(db, job_id)
    old_hash = job.dedupe_hash
    apply_fields(job, {"description": body.text.strip()[: linkedin_reader.MAX_TEXT_CHARS]})
    job.snippet_only = False
    for row in db.scalars(select(JudgeCache).where(JudgeCache.dedupe_hash == old_hash)):
        db.delete(row)
    easy_apply.clear(db, job.id)
    db.commit()
    try:
        pipeline.score_one(db, user.id, job)
    except BudgetExceeded:
        db.rollback()  # saved; scored without the AI part next run
    return _todo_item(db, user, job)
