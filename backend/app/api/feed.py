"""The ranked feed, 👍/👎 feedback, saved/applied/hidden status and suggested roles."""

from collections import Counter
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response, status
from sqlalchemy import func, or_, select

from app.agents import learning
from app.agents.matcher import pipeline
from app.api.deps import DB, CurrentUser
from app.models import Feedback, Job, JobStatus, Match
from app.profile import apply_overrides
from app.schemas import (
    FeedbackIn,
    FeedbackOut,
    FeedFlag,
    FeedItem,
    FeedLabel,
    FeedPage,
    JobStatusIn,
    JobStatusOut,
    JobStatusValue,
    MatchOut,
    SuggestedRole,
)
from app.taxonomy.onet import occupation_for_title

router = APIRouter(prefix="/api", tags=["feed"])

FLAG_COLUMNS = {
    "stretch": Match.is_stretch,
    "ai_pick": Match.is_ai_pick,
    "explore": Match.is_explore,
}
SUGGEST_AFTER_LIKES = 3


@router.get("/feed", response_model=FeedPage)
def feed(
    db: DB,
    user: CurrentUser,
    label: FeedLabel | None = None,
    flag: FeedFlag | None = None,
    job_status: Annotated[JobStatusValue | None, Query(alias="status")] = None,
    show_hidden: bool = False,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=30, ge=1, le=100),
):
    """Ranked jobs for the active resume, best first.

    By default only ranked jobs (with a final score) that aren't hidden. `show_hidden=true`
    adds jobs hidden by a deal-breaker (with the reason) or by me.
    """
    resume = pipeline.active_resume(db, user.id)
    if resume is None:
        return FeedPage(items=[], total=0, page=page, page_size=page_size)
    query = (
        select(Match, Job, Feedback, JobStatus)
        .join(Job, Job.id == Match.job_id)
        .outerjoin(Feedback, Feedback.job_id == Job.id)
        .outerjoin(JobStatus, JobStatus.job_id == Job.id)
        .where(
            Match.resume_id == resume.id,
            Job.active,
            Job.duplicate_of_id.is_(None),
            Job.resolved_job_id.is_(None),  # a LinkedIn copy shown as its ATS posting
        )
    )
    ranked = Match.final_score.is_not(None)
    hidden_by_me = JobStatus.status == "hidden"
    if show_hidden:
        query = query.where(or_(ranked, Match.label == "hidden", hidden_by_me))
    else:
        not_hidden_by_me = or_(JobStatus.status.is_(None), JobStatus.status != "hidden")
        query = query.where(ranked, Match.label != "hidden", not_hidden_by_me)
    if label:
        query = query.where(Match.label == label)
    if flag:
        query = query.where(FLAG_COLUMNS[flag].is_(True))
    if job_status:
        query = query.where(JobStatus.status == job_status)

    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.execute(
        query.order_by(Match.final_score.desc().nulls_last(), Job.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    items = [
        FeedItem(
            job=job,
            match=MatchOut.model_validate(match),
            feedback=fb and FeedbackOut.model_validate(fb),
            status=st and JobStatusOut.model_validate(st),
        )
        for match, job, fb, st in rows
    ]
    return FeedPage(items=items, total=total, page=page, page_size=page_size)


@router.get("/feed/suggested-roles", response_model=list[SuggestedRole])
def suggested_roles(db: DB, user: CurrentUser):
    """Roles to consider adding to my targets: ones where I liked 3+ AI picks."""
    resume = pipeline.active_resume(db, user.id)
    if resume is None:
        return []
    profile = apply_overrides(resume.parsed_profile or {}, resume.overrides or {})
    targets = {r.lower() for r in profile.target_roles}
    # Titles are grouped by O*NET occupation ("Backend Engineer II" and "Software Engineer,
    # Payments" are both Software Developers), and roles I already target are skipped.
    target_occupations = {o.code for r in profile.target_roles if (o := occupation_for_title(r))}
    rows = db.execute(
        select(Match, Job)
        .join(Job, Job.id == Match.job_id)
        .join(Feedback, Feedback.job_id == Job.id)
        .where(Match.resume_id == resume.id, Match.is_ai_pick.is_(True), Feedback.thumb == "up")
    ).all()
    counts: Counter = Counter()
    names: dict[str, str] = {}
    for match, job in rows:
        occupation = occupation_for_title(match.explore_role or job.title)
        if occupation is not None and occupation.code in target_occupations:
            continue
        role = match.explore_role or (occupation.title if occupation else job.title)
        names.setdefault(role.lower(), role)
        counts[role.lower()] += 1
    return [
        SuggestedRole(role=names[key], liked_ai_picks=n)
        for key, n in counts.most_common()
        if n >= SUGGEST_AFTER_LIKES and key not in targets
    ]


@router.get("/feed/{job_id}", response_model=FeedItem)
def feed_item(job_id: int, db: DB, user: CurrentUser):
    """One job with its match for the active resume (the Job detail screen)."""
    resume = pipeline.active_resume(db, user.id)
    row = None
    if resume is not None:
        row = db.execute(
            select(Match, Job, Feedback, JobStatus)
            .join(Job, Job.id == Match.job_id)
            .outerjoin(Feedback, Feedback.job_id == Job.id)
            .outerjoin(JobStatus, JobStatus.job_id == Job.id)
            .where(Match.resume_id == resume.id, Job.id == job_id)
        ).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No match for this job yet")
    match, job, fb, st = row
    return FeedItem(
        job=job,
        match=MatchOut.model_validate(match),
        feedback=fb and FeedbackOut.model_validate(fb),
        status=st and JobStatusOut.model_validate(st),
    )


def _job_or_404(db: DB, job_id: int) -> Job:
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found")
    return job


@router.post("/feedback", response_model=FeedbackOut)
def give_feedback(body: FeedbackIn, db: DB, user: CurrentUser):
    """👍/👎 a job (replaces an earlier rating), then re-score the ranked jobs with the
    updated taste profile."""
    job = _job_or_404(db, body.job_id)
    row = db.scalar(select(Feedback).where(Feedback.job_id == body.job_id))
    if row is None:
        # What the job's scores were before this rating moves the taste profile: the
        # learned weights train on these (app/agents/learning.py).
        row = Feedback(
            job_id=body.job_id, thumb=body.thumb, signals=learning.snapshot(db, user.id, job)
        )
        db.add(row)
    row.thumb, row.reason = body.thumb, body.reason
    db.commit()
    pipeline.rescore(db, user.id)
    return row


@router.delete("/feedback/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_feedback(job_id: int, db: DB, user: CurrentUser):
    row = db.scalar(select(Feedback).where(Feedback.job_id == job_id))
    if row is not None:
        db.delete(row)
        db.commit()
        pipeline.rescore(db, user.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/jobs/{job_id}/status", response_model=JobStatusOut)
def set_status(job_id: int, body: JobStatusIn, db: DB, _: CurrentUser):
    """Mark a job saved, applied or hidden (hidden = gone from my feed)."""
    _job_or_404(db, job_id)
    row = db.scalar(select(JobStatus).where(JobStatus.job_id == job_id))
    if row is None:
        row = JobStatus(job_id=job_id, status=body.status)
        db.add(row)
    row.status, row.notes = body.status, body.notes
    db.commit()
    return row


@router.delete("/jobs/{job_id}/status", status_code=status.HTTP_204_NO_CONTENT)
def clear_status(job_id: int, db: DB, _: CurrentUser):
    row = db.scalar(select(JobStatus).where(JobStatus.job_id == job_id))
    if row is not None:
        db.delete(row)
        db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
