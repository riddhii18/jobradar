"""LinkedIn Link Reader agent: a shared LinkedIn job link + the job text I pasted -> a job.

The app NEVER fetches the LinkedIn URL. It only reads the job id from it. Everything
else comes from the text I pasted, which the LLM turns into a `LinkedInJob`.
"""

import re
from typing import Literal
from urllib.parse import parse_qs, urlsplit

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents import discovery, resolver
from app.agents.organizer import LINKEDIN_SOURCES, apply_fields, resolve_duplicates
from app.db import utcnow
from app.llm import complete_structured
from app.models import Company, Job

SOURCE = "linkedin_manual"
MAX_TEXT_CHARS = 20_000

INSTRUCTIONS = """You read the text of one job posting that a user copied from LinkedIn.
Extract the job's details. Rules:
- Use only facts in the text; use null for anything not stated. Never invent.
- `company` is the hiring company's name, not "LinkedIn".
- `employment_type`: full_time, part_time, contract or internship (null if not stated).
- `remote`: true if fully remote, false if on-site or hybrid, null if not stated.
- `requirements`: the main required skills/qualifications as short bullet phrases (max 15).
- `description`: the job description itself, cleaned of page clutter (buttons, "Show more",
  applicant counts, "similar jobs", recruiter widgets). Keep the wording; don't summarise."""


class LinkedInJob(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    company: str = Field(min_length=1, max_length=255)
    location: str | None = None
    remote: bool | None = None
    employment_type: Literal["full_time", "part_time", "contract", "internship"] | None = None
    requirements: list[str] = Field(default_factory=list, max_length=30)
    description: str = ""


def linkedin_job_id(url: str) -> str:
    """Return the numeric job id from a linkedin.com/jobs link, or raise ValueError.

    Accepts /jobs/view/123, /jobs/view/some-title-123, and ?currentJobId=123 links.
    """
    parts = urlsplit(url.strip() if "://" in url else "https://" + url.strip())
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or not (
        host == "linkedin.com" or host.endswith(".linkedin.com")
    ):
        raise ValueError("not a linkedin.com link")
    if not parts.path.startswith("/jobs"):
        raise ValueError("not a LinkedIn jobs link")
    match = re.search(r"/jobs/view/(?:[^/]*?-)?(\d{6,})", parts.path)
    if match:
        return match.group(1)
    current = (parse_qs(parts.query).get("currentJobId") or [""])[0]
    if current.isdigit():
        return current
    raise ValueError("couldn't find the job id in this LinkedIn link")


def read(db: Session, url: str, text: str) -> tuple[Job, LinkedInJob]:
    """Extract the job from the pasted text and save (or update) it. Raises LLMError."""
    job_id = linkedin_job_id(url)
    extracted = complete_structured(
        db,
        purpose="linkedin_reader",
        instructions=INSTRUCTIONS,
        user_input=text[:MAX_TEXT_CHARS],
        schema=LinkedInJob,
    )
    description = extracted.description or text.strip()
    if extracted.requirements:
        bullets = "\n".join(f"- {r}" for r in extracted.requirements)
        description = f"{description}\n\nKey requirements:\n{bullets}"

    company = db.scalar(
        select(Company).where(func.lower(Company.name) == extracted.company.strip().lower())
    )
    # The same LinkedIn id may already be here from an alert email: fill that job in.
    job = db.scalar(
        select(Job)
        .where(Job.source.in_(LINKEDIN_SOURCES), Job.external_id == job_id)
        .order_by(Job.source != SOURCE)
    )
    now = utcnow()
    if job is None:
        job = Job(source=SOURCE, external_id=job_id, first_seen_at=now)
        db.add(job)
    job.snippet_only = False
    old_hash = job.dedupe_hash
    apply_fields(
        job,
        {
            "company_name": extracted.company.strip(),
            "title": extracted.title.strip(),
            "location": extracted.location,
            "remote": extracted.remote,
            "employment_type": extracted.employment_type,
            "description": description,
            # Canonical link without tracking parameters. Stored, never fetched.
            "apply_url": f"https://www.linkedin.com/jobs/view/{job_id}/",
        },
    )
    job.company_id = company.id if company else None
    job.last_seen_at = now
    job.active = True
    job.missed_polls = 0
    db.flush()
    for hash_ in {old_hash, job.dedupe_hash} - {None}:
        resolve_duplicates(db, hash_)
    # Is it on the company's own board? Then the feed shows that posting instead.
    resolver.resolve_job(db, job)
    # Links in the pasted text (e.g. "Apply on company website") may name the company's
    # own job board: queue it for Discovery. Nothing here is fetched now.
    discovery.record_urls(
        db, discovery.urls_in_text(text), "linkedin",
        {u: extracted.company.strip() for u in discovery.urls_in_text(text)},
    )  # fmt: skip
    db.commit()
    db.refresh(job)
    return job, extracted
