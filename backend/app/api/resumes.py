import uuid
from pathlib import Path

from fastapi import APIRouter, HTTPException, UploadFile, status
from pydantic import ValidationError
from sqlalchemy import func, select

from app.agents.resume_reader import DOCX, PDF
from app.api.deps import DB, CurrentUser
from app.config import get_settings
from app.models import Resume, User
from app.profile import apply_overrides
from app.schemas import OverridesIn, ResumeOut

router = APIRouter(prefix="/api/resumes", tags=["resumes"])

# Allowed files: extension -> (content type, the bytes every such file starts with).
# Checking the first bytes means a renamed .exe is rejected even with a .pdf name.
ALLOWED = {
    ".pdf": (PDF, b"%PDF-"),
    ".docx": (DOCX, b"PK\x03\x04"),  # a DOCX file is a zip archive
}


def to_out(resume: Resume) -> ResumeOut:
    profile = None
    if resume.parsed_profile is not None:
        try:
            profile = apply_overrides(resume.parsed_profile, resume.overrides).model_dump()
        except ValidationError:
            profile = resume.parsed_profile
    return ResumeOut(
        id=resume.id,
        version=resume.version,
        filename=resume.filename,
        content_type=resume.content_type,
        status=resume.status,
        error=resume.error,
        is_active=resume.is_active,
        created_at=resume.created_at,
        parsed_at=resume.parsed_at,
        parsed_profile=resume.parsed_profile,
        overrides=resume.overrides,
        profile=profile,
        has_embedding=resume.embedding is not None,
    )


def _get(db: DB, user: User, resume_id: int) -> Resume:
    resume = db.get(Resume, resume_id)
    if resume is None or resume.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Resume not found")
    return resume


@router.post("", response_model=ResumeOut, status_code=status.HTTP_202_ACCEPTED)
def upload_resume(file: UploadFile, db: DB, user: CurrentUser):
    """Upload a PDF or DOCX. Parsing runs in the background; poll GET /api/resumes/{id}."""
    from app.worker import parse_resume

    settings = get_settings()
    filename = Path(file.filename or "resume").name
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Upload a .pdf or .docx file")
    content_type, magic = ALLOWED[ext]

    max_bytes = settings.max_upload_mb * 1024 * 1024
    data = file.file.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE, f"File is over {settings.max_upload_mb} MB"
        )
    if not data.startswith(magic):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"This is not a valid {ext} file")

    # Stored under a random name: the uploaded filename never becomes a path on disk.
    upload_dir = Path(settings.upload_dir)
    upload_dir.mkdir(parents=True, exist_ok=True)
    path = upload_dir / f"resume-{uuid.uuid4().hex}{ext}"
    path.write_bytes(data)

    last_version = db.scalar(select(func.max(Resume.version)).where(Resume.user_id == user.id))
    resume = Resume(
        user_id=user.id,
        version=(last_version or 0) + 1,
        filename=filename[:255],
        file_path=str(path),
        content_type=content_type,
        status="queued",
        overrides={},
        is_active=False,
    )
    db.add(resume)
    db.commit()
    parse_resume.delay(resume.id)
    db.refresh(resume)
    return to_out(resume)


@router.get("", response_model=list[ResumeOut])
def list_resumes(db: DB, user: CurrentUser):
    rows = db.scalars(
        select(Resume).where(Resume.user_id == user.id).order_by(Resume.version.desc())
    )
    return [to_out(r) for r in rows]


@router.get("/active", response_model=ResumeOut)
def active_resume(db: DB, user: CurrentUser):
    resume = db.scalar(select(Resume).where(Resume.user_id == user.id, Resume.is_active))
    if resume is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No parsed resume yet")
    return to_out(resume)


@router.get("/{resume_id}", response_model=ResumeOut)
def get_resume(resume_id: int, db: DB, user: CurrentUser):
    return to_out(_get(db, user, resume_id))


@router.put("/{resume_id}/overrides", response_model=ResumeOut)
def set_overrides(resume_id: int, body: OverridesIn, db: DB, user: CurrentUser):
    """Correct what the AI got wrong, e.g. {"overrides": {"level": "junior"}}."""
    resume = _get(db, user, resume_id)
    if resume.parsed_profile is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Resume is not parsed yet")
    try:
        apply_overrides(resume.parsed_profile, body.overrides)
    except ValidationError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, exc.errors(include_url=False)
        ) from exc
    resume.overrides = body.overrides
    db.commit()
    return to_out(resume)


@router.post("/{resume_id}/activate", response_model=ResumeOut)
def activate(resume_id: int, db: DB, user: CurrentUser):
    """Switch back to an older parsed version."""
    resume = _get(db, user, resume_id)
    if resume.status != "parsed":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only a parsed resume can be active")
    for other in db.scalars(select(Resume).where(Resume.user_id == user.id, Resume.is_active)):
        other.is_active = False
    db.flush()
    resume.is_active = True
    db.commit()
    return to_out(resume)


@router.post("/{resume_id}/retry", response_model=ResumeOut, status_code=status.HTTP_202_ACCEPTED)
def retry(resume_id: int, db: DB, user: CurrentUser):
    """Parse a failed resume again (e.g. after the LLM was rate-limited)."""
    from app.worker import parse_resume

    resume = _get(db, user, resume_id)
    if resume.status != "failed":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only a failed resume can be retried")
    resume.status, resume.error = "queued", None  # the app shows it as waiting again
    db.commit()
    parse_resume.delay(resume.id)
    db.refresh(resume)
    return to_out(resume)
