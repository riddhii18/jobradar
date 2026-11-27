from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import func, or_, select, text

from app.api.deps import DB, CurrentUser
from app.models import Job
from app.schemas import JobDetail, JobPage

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


@router.get("", response_model=JobPage)
def list_jobs(
    db: DB,
    _: CurrentUser,
    source: str | None = None,
    company_id: int | None = None,
    active: bool | None = True,
    q: str | None = Query(default=None, max_length=200, description="Search text"),
    include_duplicates: bool = False,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
):
    """Newest first. Matching and ranking come in M4."""
    query = select(Job)
    if source:
        query = query.where(Job.source == source)
    if company_id is not None:
        query = query.where(Job.company_id == company_id)
    if active is not None:
        query = query.where(Job.active == active)
    if not include_duplicates:
        query = query.where(Job.duplicate_of_id.is_(None), Job.resolved_job_id.is_(None))
    order = [Job.first_seen_at.desc(), Job.id.desc()]
    if q:
        if db.get_bind().dialect.name == "postgresql":
            # Full-text search on the generated tsvector column (title + company + body).
            tsquery = func.websearch_to_tsquery("english", q)
            match = text("jobs.search_vector @@ websearch_to_tsquery('english', :q)")
            query = query.where(match.bindparams(q=q))
            order = [func.ts_rank(text("jobs.search_vector"), tsquery).desc(), *order]
        else:  # SQLite in tests: plain substring match
            like = f"%{q}%"
            query = query.where(or_(Job.title.ilike(like), Job.company_name.ilike(like)))

    total = db.scalar(select(func.count()).select_from(query.order_by(None).subquery()))
    items = db.scalars(query.order_by(*order).offset((page - 1) * page_size).limit(page_size))
    return JobPage(items=list(items), total=total or 0, page=page, page_size=page_size)


@router.get("/{job_id}", response_model=JobDetail)
def get_job(job_id: int, db: DB, _: CurrentUser):
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found")
    return job
