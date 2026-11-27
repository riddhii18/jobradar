"""Resume Reader agent: uploaded file -> plain text -> CandidateProfile (LLM) -> embedding.

Runs as the Celery task `app.worker.parse_resume`. On success the resume becomes the active
version and the deal-breaker settings are pre-filled from it (until the user edits them).
"""

import logging
from pathlib import Path

import mammoth
from pypdf import PdfReader
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.db import SessionLocal, utcnow
from app.embeddings import embed
from app.llm import complete_structured
from app.models import Resume
from app.preferences import prefill_from_profile
from app.profile import CandidateProfile, profile_text

log = logging.getLogger(__name__)

PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

MAX_PROMPT_CHARS = 30_000  # a long resume is ~10k characters; this guards against junk files

INSTRUCTIONS = """You read resumes and extract a structured candidate profile for a job finder.
Rules:
- Use only facts in the resume. Use null or empty lists for anything missing; never invent.
- Dates as YYYY-MM (or YYYY if only the year is given). A current role has end = null.
- total_years_experience: relevant professional experience only. Full-time roles count
  fully; internships, co-ops, part-time and research count about half; overlaps count once.
- level: judge from real experience, not from the latest title. A student or recent
  graduate with internships is "new_grad"; do not under-rate strong experience.
- target_roles: 3-6 job titles the person is clearly qualified for.
- related_roles: 3-6 adjacent titles they could plausibly do given their skills.
- search_queries: 5-10 short keyword queries a job board would understand.
- skills: group by category (e.g. languages, frameworks, databases, cloud, tools)."""


def extract_text(path: Path, content_type: str) -> str:
    if content_type == PDF:
        reader = PdfReader(path)
        return "\n".join(page.extract_text() or "" for page in reader.pages).strip()
    if content_type == DOCX:
        with path.open("rb") as f:
            return mammoth.extract_raw_text(f).value.strip()
    raise ValueError(f"unsupported content type {content_type}")


def read_resume(db: Session, resume: Resume) -> None:
    """Parse one resume and save the results. Raises on any failure."""
    resume.text = extract_text(Path(resume.file_path), resume.content_type)
    if len(resume.text) < 50:
        raise ValueError("no text found in the file (is it a scanned image?)")

    profile = complete_structured(
        db,
        purpose="resume_reader",
        instructions=INSTRUCTIONS,
        user_input=resume.text[:MAX_PROMPT_CHARS],
        schema=CandidateProfile,
    )
    resume.parsed_profile = profile.model_dump()
    resume.embedding = embed(profile_text(profile))

    # Make this the active version. Deactivate the others first (flush) so the
    # "one active resume per user" unique index never sees two at once.
    db.execute(
        update(Resume)
        .where(Resume.user_id == resume.user_id, Resume.id != resume.id)
        .values(is_active=False)
    )
    db.flush()
    resume.is_active = True
    prefill_from_profile(db, resume.user_id, profile)


def run(resume_id: int) -> None:
    with SessionLocal() as db:
        resume = db.get(Resume, resume_id)
        if resume is None or resume.status not in ("queued", "failed"):
            return
        resume.status = "parsing"
        resume.error = None
        db.commit()
        try:
            read_resume(db, resume)
            resume.status = "parsed"
            resume.parsed_at = utcnow()
            db.commit()
        except Exception as exc:
            db.rollback()
            log.exception("resume %s failed", resume_id)
            resume = db.get(Resume, resume_id)
            resume.status = "failed"
            resume.error = f"{type(exc).__name__}: {exc}"[:2000]
            db.commit()
