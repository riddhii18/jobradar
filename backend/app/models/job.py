from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import utcnow
from app.models.base import Base, TimestampMixin
from app.models.resume import EmbeddingType


class Company(TimestampMixin, Base):
    """A company job board we poll, e.g. Greenhouse board "stripe"."""

    __tablename__ = "companies"
    __table_args__ = (
        UniqueConstraint("ats", "ats_token", name="uq_companies_ats_token"),
        Index("ix_companies_enabled_tier", "enabled", "tier"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    ats: Mapped[str] = mapped_column(String(30))  # greenhouse | lever | ashby | workday | ...
    ats_token: Mapped[str] = mapped_column(String(255))  # the board name in the ATS URL
    careers_url: Mapped[str | None] = mapped_column(String(500))
    # 1 = every run, 2 = daily, 3 = weekly. Recomputed after each run (app/agents/tiers.py).
    tier: Mapped[int] = mapped_column(Integer, default=2)
    # seed | manual | commoncrawl | github | aggregator | linkedin
    discovered_via: Mapped[str] = mapped_column(String(50), default="seed")
    watch: Mapped[bool] = mapped_column(Boolean, default=False)  # a favourite
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)  # polled at all?
    last_polled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_job_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    # Career-Page Reader (ats="custom"): sha256 of the cleaned page text + links. Unchanged
    # hash = no LLM call. Set only after a successful extraction.
    page_hash: Mapped[str | None] = mapped_column(String(64))


class Job(Base):
    """One job posting, normalised from any source.

    `search_vector` (Postgres full-text) exists only in the database: it is a generated
    column created by migration 0003, so it is not mapped here (tests run on SQLite).
    """

    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint("source", "external_id", name="uq_jobs_source_external_id"),
        Index("ix_jobs_dedupe_hash", "dedupe_hash"),
        Index("ix_jobs_company_id", "company_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(30))  # an ATS, a feed, or linkedin_manual
    external_id: Mapped[str] = mapped_column(String(255))  # the id inside that source
    dedupe_hash: Mapped[str] = mapped_column(String(40))  # sha1(company|title|city)
    # Set when another copy of the same job (same dedupe_hash) is preferred, e.g. the
    # company's own ATS posting over a pasted LinkedIn copy. Feeds hide duplicates.
    duplicate_of_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"))
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id", ondelete="SET NULL"))
    company_name: Mapped[str] = mapped_column(String(255))
    title: Mapped[str] = mapped_column(String(500))
    location: Mapped[str | None] = mapped_column(String(500))
    remote: Mapped[bool | None] = mapped_column(Boolean)
    employment_type: Mapped[str | None] = mapped_column(String(50))
    salary_min: Mapped[int | None] = mapped_column(Integer)
    salary_max: Mapped[int | None] = mapped_column(Integer)
    salary_currency: Mapped[str | None] = mapped_column(String(10))
    description: Mapped[str] = mapped_column(Text, default="")
    apply_url: Mapped[str | None] = mapped_column(String(1000))
    ats_type: Mapped[str | None] = mapped_column(String(30))
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    missed_polls: Mapped[int] = mapped_column(Integer, default=0)  # polls in a row it was gone
    embedding: Mapped[list[float] | None] = mapped_column(EmbeddingType)  # filled in M4
    # Job Resolver (LinkedIn jobs only, app/agents/resolver.py):
    #   pending        not checked yet (or its ATS match went away)
    #   matched        the company's own ATS posting was found: `resolved_job_id` points at
    #                  it and the feed shows that card (ATS apply link, full description)
    #   linkedin_only  not on any board we know: shown on the LinkedIn to-do tab
    resolution: Mapped[str | None] = mapped_column(String(20), index=True)
    resolved_job_id: Mapped[int | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="SET NULL", name="fk_jobs_resolved_job_id")
    )
    # True while the description is only an alert email's short snippet (scored provisionally).
    snippet_only: Mapped[bool] = mapped_column(Boolean, default=False)
