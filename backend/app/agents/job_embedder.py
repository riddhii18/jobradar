"""Job Embedder: fills `jobs.embedding` for active jobs that have none yet.

New jobs start without an embedding, and the Organizer clears it when a job's title,
company or description changes, so "embedding IS NULL" means "new or changed".
Duplicates are skipped: only the canonical copy is matched.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import embeddings
from app.models import Job

BATCH_SIZE = 64
# bge-small reads at most 512 tokens (~2,000 characters of English); the rest is ignored
# anyway, and the first part of a posting (title, summary, requirements) matters most.
MAX_CHARS = 2000


def job_text(job: Job) -> str:
    """The text the embedding, the reranker and the keyword score look at."""
    return f"{job.title} at {job.company_name}\n{job.description}"[:MAX_CHARS]


def embed_pending(db: Session, limit: int | None = None) -> int:
    """Embed jobs in batches, committing each batch. Returns how many were embedded."""
    query = (
        select(Job.id)
        .where(
            Job.active,
            Job.duplicate_of_id.is_(None),
            Job.resolved_job_id.is_(None),
            Job.embedding.is_(None),
        )
        .order_by(Job.id)
    )
    if limit:
        query = query.limit(limit)
    ids = list(db.scalars(query))
    for start in range(0, len(ids), BATCH_SIZE):
        jobs = db.scalars(select(Job).where(Job.id.in_(ids[start : start + BATCH_SIZE]))).all()
        vectors = embeddings.embed_many([job_text(job) for job in jobs])
        for job, vector in zip(jobs, vectors, strict=True):
            job.embedding = vector
        db.commit()
    return len(ids)
