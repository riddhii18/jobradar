"""Organizer agent: turns collected postings into rows in `jobs`.

- Upsert on (source, external_id): new postings are inserted, known ones updated.
- `last_seen_at` is refreshed for every posting still on the board.
- A job missing from its board in 2 polls in a row is marked inactive (one missed poll
  could be a glitch on their side). If it comes back, it is active again.
- dedupe_hash = sha1(company | title | city), all normalised. When several jobs share a
  hash (e.g. the company's Greenhouse copy and a LinkedIn link I pasted), one is kept as
  the canonical copy, preferring the direct ATS source, and the others point to it via
  `duplicate_of_id`. Feeds hide duplicates.
- Feeds (aggregator APIs, GitHub lists) go through `organize_feed`: same upsert, jobs are
  linked to a known company by name, and they expire differently (see its docstring).
"""

import hashlib
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.sources.base import ATS_SOURCES, RawPosting
from app.ats import detect_ats
from app.db import ensure_utc
from app.models import Company, Job

MISSED_POLLS_TO_DEACTIVATE = 2
FEED_MAX_AGE = timedelta(days=21)  # search-feed jobs not seen for this long are inactive

# Lower = preferred as the canonical copy of a duplicated job: the company's own ATS
# posting first, then community lists, then aggregators, then a pasted LinkedIn copy.
SOURCE_PRIORITY = {
    **dict.fromkeys(("greenhouse", "lever", "ashby", "workday", "smartrecruiters", "workable"), 0),
    "career_page": 1,  # the company's own site, read by the Career-Page Reader
    "github_newgrad": 4,
    **dict.fromkeys(("adzuna", "jooble", "usajobs"), 6),
    "linkedin_manual": 10,
    "linkedin_alert": 11,  # only a short snippet from an alert email
}
LINKEDIN_SOURCES = ("linkedin_manual", "linkedin_alert")
# A company's own postings: what the Job Resolver matches LinkedIn jobs against.
OWN_SOURCES = (*ATS_SOURCES, "career_page")

COMPANY_SUFFIXES = {"inc", "llc", "ltd", "corp", "corporation", "co", "plc", "gmbh", "limited"}

# Fields copied from a posting onto the job row (and compared to detect updates).
FIELDS = (
    "company_name", "title", "location", "remote", "employment_type", "salary_min",
    "salary_max", "salary_currency", "description", "apply_url", "posted_at",
)  # fmt: skip


# Changing these makes the job's embedding stale, so it is cleared and recomputed.
EMBEDDED_FIELDS = {"title", "company_name", "description"}


@dataclass
class OrganizeResult:
    new: int = 0
    updated: int = 0
    unchanged: int = 0
    deactivated: int = 0

    def as_dict(self) -> dict[str, int]:
        return asdict(self)


# ---------- normalisation and the dedupe hash ----------


def _words(text: str | None) -> list[str]:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).split()


def normalize_company(name: str) -> str:
    words = _words(name.replace("&", " and "))
    while len(words) > 1 and words[-1] in COMPANY_SUFFIXES:
        words.pop()
    return " ".join(words)


def normalize_title(title: str) -> str:
    return " ".join(_words(title))


def normalize_city(location: str | None) -> str:
    """'San Francisco, CA • New York, NY' -> 'san francisco'. Remote-only -> 'remote'."""
    if not location:
        return ""
    first = re.split(r"[,;•|/()]| - ", location)[0]
    city = " ".join(_words(first))
    return "remote" if "remote" in city else city


def dedupe_hash(company: str, title: str, location: str | None) -> str:
    key = f"{normalize_company(company)}|{normalize_title(title)}|{normalize_city(location)}"
    return hashlib.sha1(key.encode()).hexdigest()


# ---------- saving ----------


def apply_fields(job: Job, values: dict[str, Any]) -> bool:
    """Copy values onto the job. Returns True if anything changed."""
    changed = False
    for field in FIELDS:
        if field not in values:
            continue
        old, new = getattr(job, field), values[field]
        if isinstance(old, datetime):  # SQLite returns naive datetimes; compare as UTC
            old = ensure_utc(old)
        if old != new:
            setattr(job, field, new)
            changed = True
            if field in EMBEDDED_FIELDS:
                job.embedding = None  # re-embedded by the next run (app/agents/job_embedder.py)
    job.dedupe_hash = dedupe_hash(job.company_name, job.title, job.location)
    return changed


def resolve_duplicates(db: Session, hash_: str) -> None:
    """Among jobs sharing a dedupe hash, keep one canonical copy and point the rest at it."""
    jobs = db.scalars(select(Job).where(Job.dedupe_hash == hash_)).all()
    if not jobs:
        return
    canonical = min(jobs, key=lambda j: (not j.active, SOURCE_PRIORITY.get(j.source, 5), j.id))
    for job in jobs:
        job.duplicate_of_id = None if job is canonical else canonical.id


def ats_type_of(posting: RawPosting) -> str | None:
    """The ATS behind a posting: its source for board postings, else read from the link."""
    if posting.source in ATS_SOURCES:
        return posting.source
    detected = detect_ats(posting.apply_url) if posting.apply_url else None
    return detected[0] if detected else None


def _upsert(
    db: Session,
    postings: list[RawPosting],
    existing: dict[str, Job],
    now: datetime,
    result: OrganizeResult,
    touched: set[str],
    company_for: Callable[[RawPosting], Company | None],
) -> set[str]:
    """Insert new postings and update known ones. Returns the external ids seen."""
    seen: set[str] = set()
    for posting in postings:
        if posting.external_id in seen:
            continue
        seen.add(posting.external_id)
        # Only what the source actually set: a "listing only" posting keeps the description.
        values = posting.model_dump(exclude={"source", "external_id"}, exclude_unset=True)
        job = existing.get(posting.external_id)
        if job is None:
            company = company_for(posting)
            job = Job(
                source=posting.source,
                external_id=posting.external_id,
                company_id=company.id if company else None,
                ats_type=ats_type_of(posting),
                first_seen_at=now,
                description="",
            )
            apply_fields(job, values)
            db.add(job)
            result.new += 1
        else:
            old_hash = job.dedupe_hash
            if apply_fields(job, values) or not job.active:
                result.updated += 1
            else:
                result.unchanged += 1
            touched.add(old_hash)
        job.last_seen_at = now
        job.active = True
        job.missed_polls = 0
        touched.add(job.dedupe_hash)
    return seen


def _count_misses(
    existing: dict[str, Job], seen: set[str], result: OrganizeResult, touched: set[str]
) -> None:
    """A job missing from a complete listing 2 polls in a row is marked inactive."""
    for external_id, job in existing.items():
        if external_id in seen or not job.active:
            continue
        job.missed_polls += 1
        if job.missed_polls >= MISSED_POLLS_TO_DEACTIVATE:
            job.active = False
            result.deactivated += 1
            touched.add(job.dedupe_hash)


def _finish(db: Session, touched: set[str]) -> None:
    db.flush()  # give new jobs their ids before linking duplicates
    for hash_ in touched:
        resolve_duplicates(db, hash_)


def known_ids(db: Session, company: Company) -> frozenset[str]:
    """External ids already stored for a board (Workday/SmartRecruiters skip their details)."""
    return frozenset(
        db.scalars(
            select(Job.external_id).where(Job.company_id == company.id, Job.source == company.ats)
        )
    )


def organize_board(
    db: Session, company: Company, postings: list[RawPosting], now: datetime
) -> OrganizeResult:
    """Save one successful poll of a company's board. The caller commits."""
    result = OrganizeResult()
    existing = {
        job.external_id: job
        for job in db.scalars(
            select(Job).where(Job.company_id == company.id, Job.source == company.ats)
        )
    }
    touched: set[str] = set()
    seen = _upsert(db, postings, existing, now, result, touched, lambda _: company)
    _count_misses(existing, seen, result, touched)
    if postings:
        company.last_job_seen_at = now
    _finish(db, touched)
    return result


def organize_feed(
    db: Session, source: str, postings: list[RawPosting], now: datetime, *, complete: bool
) -> OrganizeResult:
    """Save postings from a feed (aggregator API or community list) covering many companies.

    complete=True: the feed lists every open job (a GitHub list), so jobs missing from it
    count as missed polls, like a board. complete=False: search results (Adzuna...), where a
    missing job just didn't match today's query, so jobs age out after FEED_MAX_AGE instead.
    Jobs are linked to a known company by name when there is one.
    """
    result = OrganizeResult()
    ids = list({p.external_id for p in postings})
    existing: dict[str, Job] = {}
    for start in range(0, len(ids), 500):  # keep the IN (...) list a sane size
        chunk = ids[start : start + 500]
        for job in db.scalars(select(Job).where(Job.source == source, Job.external_id.in_(chunk))):
            existing[job.external_id] = job
    companies = {normalize_company(c.name): c for c in db.scalars(select(Company))}
    touched: set[str] = set()
    seen = _upsert(
        db, postings, existing, now, result, touched,
        lambda p: companies.get(normalize_company(p.company_name)),
    )  # fmt: skip
    if complete:
        query = select(Job).where(Job.source == source, Job.active)
        everything = {j.external_id: j for j in db.scalars(query)}
        _count_misses(everything, seen, result, touched)
    else:
        cutoff = now - FEED_MAX_AGE
        for job in db.scalars(select(Job).where(Job.source == source, Job.active)):
            if job.external_id not in seen and ensure_utc(job.last_seen_at) < cutoff:
                job.active = False
                result.deactivated += 1
                touched.add(job.dedupe_hash)
    _finish(db, touched)
    return result


def organize_career_page(
    db: Session, company: Company, postings: list[RawPosting], now: datetime
) -> OrganizeResult:
    """Save one successful read of a custom careers page (source "career_page").

    Unlike a board, the page is only re-read when its content hash changed, and the LLM
    read the whole list, so a job that vanished from it is deactivated straight away.
    The caller commits.
    """
    result = OrganizeResult()
    query = select(Job).where(Job.company_id == company.id, Job.source == "career_page")
    existing = {job.external_id: job for job in db.scalars(query)}
    touched: set[str] = set()
    seen = _upsert(db, postings, existing, now, result, touched, lambda _: company)
    for external_id, job in existing.items():
        if external_id not in seen and job.active:
            job.active = False
            result.deactivated += 1
            touched.add(job.dedupe_hash)
    if postings:
        company.last_job_seen_at = now
    _finish(db, touched)
    return result
