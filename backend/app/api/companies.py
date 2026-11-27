from urllib.parse import urlsplit, urlunsplit

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import func, select

from app.agents.discovery import display_name
from app.api.deps import DB, CurrentUser
from app.ats import board_url, detect_ats
from app.models import Company, DiscoveryCandidate
from app.schemas import CompaniesSummary, CompanyIn, CompanyOut, CompanyUpdate

router = APIRouter(prefix="/api/companies", tags=["companies"])


@router.get("", response_model=list[CompanyOut])
def list_companies(
    db: DB,
    _: CurrentUser,
    q: str | None = None,
    ats: str | None = None,
    tier: int | None = None,
    discovered_via: str | None = None,
    watch: bool | None = None,
    enabled: bool | None = None,
    limit: int = Query(500, ge=1, le=5000),
):
    """Watched companies first, then by name. `limit` keeps the list light once discovery
    has added thousands of boards; use the filters (q, ats, tier...) to narrow it."""
    query = select(Company).order_by(Company.watch.desc(), func.lower(Company.name)).limit(limit)
    if q:
        query = query.where(Company.name.ilike(f"%{q}%"))
    if ats:
        query = query.where(Company.ats == ats)
    if tier is not None:
        query = query.where(Company.tier == tier)
    if discovered_via:
        query = query.where(Company.discovered_via == discovered_via)
    if watch is not None:
        query = query.where(Company.watch == watch)
    if enabled is not None:
        query = query.where(Company.enabled == enabled)
    return db.scalars(query).all()


@router.get("/summary", response_model=CompaniesSummary)
def companies_summary(db: DB, _: CurrentUser):
    """Registry size by ATS, tier and discovered_via, plus the discovery queue."""

    def counts(column, *where) -> dict[str, int]:
        rows = db.execute(select(column, func.count()).where(*where).group_by(column)).all()
        return {str(key): n for key, n in rows}

    return CompaniesSummary(
        total=db.scalar(select(func.count()).select_from(Company)) or 0,
        enabled=db.scalar(select(func.count()).select_from(Company).where(Company.enabled)) or 0,
        by_ats=counts(Company.ats),
        by_tier=counts(Company.tier, Company.enabled),
        by_discovered_via=counts(Company.discovered_via),
        discovery_queue=counts(DiscoveryCandidate.status),
    )


@router.post("", response_model=CompanyOut, status_code=status.HTTP_201_CREATED)
def add_company(body: CompanyIn, db: DB, _: CurrentUser):
    """Paste a careers URL from a supported ATS (Greenhouse, Lever, Ashby, Workday,
    SmartRecruiters, Workable), e.g. https://jobs.ashbyhq.com/ramp. Added straight away
    (not via the discovery queue): it's a board the user asked for."""
    detected = detect_ats(body.careers_url)
    if detected is None and body.custom_page:
        return add_custom_page(db, body)
    if detected is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Not a supported job-board URL. Supported: boards.greenhouse.io/<company>, "
            "jobs.lever.co/<company>, jobs.ashbyhq.com/<company>, "
            "<company>.wd5.myworkdayjobs.com/<site>, jobs.smartrecruiters.com/<company>, "
            "apply.workable.com/<company>. For any other careers page, tick "
            "'custom careers page'.",
        )
    ats, token = detected
    if db.scalar(select(Company).where(Company.ats == ats, Company.ats_token == token)):
        raise HTTPException(status.HTTP_409_CONFLICT, f"{ats} board '{token}' is already added")
    company = Company(
        name=body.name or display_name(ats, token),
        ats=ats,
        ats_token=token,
        careers_url=board_url(ats, token),
        discovered_via="manual",
        watch=body.watch,
        enabled=True,
        tier=1 if body.watch else 2,
        consecutive_failures=0,
    )
    db.add(company)
    db.commit()
    return company


def add_custom_page(db: DB, body: CompanyIn) -> Company:
    """A careers page on the company's own site, read by the Career-Page Reader."""
    parts = urlsplit(body.careers_url.strip())
    if parts.scheme != "https" or not parts.hostname:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Use the page's https:// URL")
    if not body.name:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Give the company's name")
    token = f"{parts.hostname.lower()}{parts.path.rstrip('/')}"[:255]
    if db.scalar(select(Company).where(Company.ats == "custom", Company.ats_token == token)):
        raise HTTPException(status.HTTP_409_CONFLICT, "This careers page is already added")
    company = Company(
        name=body.name,
        ats="custom",
        ats_token=token,
        careers_url=urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, "")),
        discovered_via="manual",
        watch=True,  # only watched custom pages are read: each read renders a browser page
        enabled=True,
        tier=1,
        consecutive_failures=0,
    )
    db.add(company)
    db.commit()
    return company


@router.patch("/{company_id}", response_model=CompanyOut)
def update_company(company_id: int, body: CompanyUpdate, db: DB, _: CurrentUser):
    company = db.get(Company, company_id)
    if company is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Company not found")
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(company, field, value)
    if body.enabled:
        company.consecutive_failures = 0  # re-enabled: give the board a fresh start
    db.commit()
    return company
