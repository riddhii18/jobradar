"""Job Resolver agent: find the company's own posting for each LinkedIn job.

A LinkedIn job (pasted link or alert email) is often also on the company's ATS board,
with the full description and a direct apply link. For each active LinkedIn job:

1. Find the company in the registry by normalised name ("Acme, Inc." = "acme").
   Not there? Look at other jobs from that company (GitHub lists, job APIs): if one links
   to a known ATS board, queue that board for Discovery, so a later run can match it.
2. Compare the title with each active posting from that company's own board or careers
   page: difflib similarity of the normalised titles (also with the words sorted, so
   "Engineer, Backend" ~ "Backend Engineer"). The best one at or above TITLE_THRESHOLD,
   whose location is compatible, wins.
3. Matched -> `resolution="matched"`, `resolved_job_id` = the ATS job. The feed shows only
   the ATS card. Not matched -> "linkedin_only": the job goes to the LinkedIn to-do tab.

`duplicate_of_id` is not reused here: that link is recomputed from exact dedupe hashes by
the Organizer, which would undo a fuzzy match. Unmatched jobs are re-checked every run
(the board may be added later), and a match whose ATS job went inactive is re-opened.
"""

from dataclasses import asdict, dataclass
from difflib import SequenceMatcher

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.agents import discovery
from app.agents.organizer import (
    LINKEDIN_SOURCES,
    OWN_SOURCES,
    normalize_city,
    normalize_company,
    normalize_title,
)
from app.models import Company, Job

TITLE_THRESHOLD = 0.88
# A LinkedIn location this broad says nothing about the city, so any city is compatible.
BROAD_LOCATIONS = {"united states", "usa", "us", "united kingdom", "canada", "india", "europe"}


@dataclass
class ResolveStats:
    checked: int = 0
    matched: int = 0
    linkedin_only: int = 0
    boards_queued: int = 0

    def as_dict(self) -> dict[str, int]:
        return asdict(self)


def title_similarity(a: str, b: str) -> float:
    """0..1. The better of plain and word-sorted similarity of the normalised titles."""
    na, nb = normalize_title(a), normalize_title(b)
    if not na or not nb:
        return 0.0
    plain = SequenceMatcher(None, na, nb).ratio()
    sorted_a, sorted_b = " ".join(sorted(na.split())), " ".join(sorted(nb.split()))
    return max(plain, SequenceMatcher(None, sorted_a, sorted_b).ratio())


def locations_compatible(linkedin: str | None, ats: str | None) -> bool:
    """True unless both name different cities. Multi-city ATS strings count if any city
    matches, and remote matches remote."""
    li_city = normalize_city(linkedin)
    ats_city = normalize_city(ats)
    if not li_city or not ats_city or li_city in BROAD_LOCATIONS:
        return True
    li_raw, ats_raw = (linkedin or "").lower(), (ats or "").lower()
    if "remote" in li_raw and "remote" in ats_raw:
        return True
    return li_city == ats_city or li_city in ats_raw or ats_city in li_raw


def best_match(job: Job, candidates: list[Job]) -> Job | None:
    best: tuple[float, int, Job] | None = None
    for cand in candidates:
        if not locations_compatible(job.location, cand.location):
            continue
        score = title_similarity(job.title, cand.title)
        if score < TITLE_THRESHOLD:
            continue
        exact_city = normalize_city(job.location) == normalize_city(cand.location)
        key = (score, int(exact_city), cand)
        if best is None or key[:2] > best[:2]:
            best = key
    return best[2] if best else None


def find_company(db: Session, job: Job, by_name: dict[str, Company]) -> Company | None:
    if job.company_id is not None:
        return db.get(Company, job.company_id)
    return by_name.get(normalize_company(job.company_name))


def queue_known_boards(db: Session, job: Job) -> int:
    """Company not in the registry: queue any ATS board that other jobs of the same
    company link to (e.g. a GitHub-list row pointing at its Greenhouse page)."""
    urls = db.scalars(
        select(Job.apply_url).where(
            func.lower(Job.company_name) == job.company_name.lower(),
            Job.apply_url.is_not(None),
            Job.source.not_in(LINKEDIN_SOURCES),
        )
    ).all()
    boards = discovery.boards_in_urls(urls)
    hints = dict.fromkeys(boards, job.company_name)
    return discovery.record_boards(db, boards, "linkedin", hints)


def resolve_job(
    db: Session, job: Job, by_name: dict[str, Company] | None = None
) -> tuple[str, int]:
    """Resolve one LinkedIn job. Returns (resolution, boards queued). Caller commits."""
    if by_name is None:
        by_name = {normalize_company(c.name): c for c in db.scalars(select(Company))}
    company = find_company(db, job, by_name)
    queued = 0
    match = None
    if company is None:
        queued = queue_known_boards(db, job)
    else:
        job.company_id = company.id
        candidates = db.scalars(
            select(Job).where(
                Job.company_id == company.id,
                Job.source.in_(OWN_SOURCES),
                Job.active,
                Job.duplicate_of_id.is_(None),
            )
        ).all()
        match = best_match(job, list(candidates))
    job.resolved_job_id = match.id if match else None
    job.resolution = "matched" if match else "linkedin_only"
    return job.resolution, queued


def jobs_to_check(db: Session) -> list[Job]:
    """Active LinkedIn jobs that are unresolved, LinkedIn-only, or whose match went away."""
    target = select(Job.id).where(Job.active)
    query = select(Job).where(
        Job.source.in_(LINKEDIN_SOURCES),
        Job.active,
        or_(
            Job.resolution.is_(None),
            Job.resolution != "matched",
            Job.resolved_job_id.is_(None),
            Job.resolved_job_id.not_in(target),
        ),
    )
    return list(db.scalars(query))


def resolve_pending(db: Session) -> ResolveStats:
    """The resolver stage of a run. Commits."""
    stats = ResolveStats()
    by_name = {normalize_company(c.name): c for c in db.scalars(select(Company))}
    for job in jobs_to_check(db):
        resolution, queued = resolve_job(db, job, by_name)
        stats.checked += 1
        stats.boards_queued += queued
        if resolution == "matched":
            stats.matched += 1
        else:
            stats.linkedin_only += 1
    db.commit()
    return stats
