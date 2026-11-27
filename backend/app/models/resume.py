from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin

EMBEDDING_DIM = 384  # bge-small-en-v1.5

# pgvector column on Postgres; tests run on SQLite, where the vector is stored as a JSON list.
# none_as_null: a missing embedding is SQL NULL (not JSON "null"), so "IS NULL" works on both.
EmbeddingType = Vector(EMBEDDING_DIM).with_variant(JSON(none_as_null=True), "sqlite")


class Resume(TimestampMixin, Base):
    """One uploaded version of the master resume and what the Resume Reader made of it.

    Each upload is a new version. Exactly one parsed version is active; matching uses it.
    """

    __tablename__ = "resumes"
    __table_args__ = (
        UniqueConstraint("user_id", "version", name="uq_resumes_user_version"),
        # At most one active resume per user, enforced by the database.
        Index(
            "uq_resumes_one_active",
            "user_id",
            unique=True,
            postgresql_where=text("is_active"),
            sqlite_where=text("is_active"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer)
    filename: Mapped[str] = mapped_column(String(255))  # the name it was uploaded with
    file_path: Mapped[str] = mapped_column(String(500))  # where it is stored on disk
    content_type: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(20), default="queued")
    # queued -> parsing -> parsed | failed
    error: Mapped[str | None] = mapped_column(Text)
    text: Mapped[str | None] = mapped_column(Text)  # plain text extracted from the file
    parsed_profile: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # CandidateProfile
    overrides: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # user's corrections
    embedding: Mapped[list[float] | None] = mapped_column(EmbeddingType)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    parsed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
