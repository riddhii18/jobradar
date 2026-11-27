from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin

DISCOVERY_STATUSES = ("pending", "verified", "rejected", "blocked")


class DiscoveryCandidate(TimestampMixin, Base):
    """A job board spotted in some URL, waiting to be checked (see app/agents/discovery.py).

    pending  -> not checked yet (or a temporary error; retried up to MAX_ATTEMPTS times)
    verified -> one API call found a live board; `company_id` is the row it became
    rejected  -> the API says there is no such board (404...), so it is never re-checked
    blocked   -> robots.txt doesn't let us call that API
    Keeping rejected tokens here means the same dead link in tomorrow's GitHub list costs
    nothing, and the companies table only ever holds boards that really exist.
    """

    __tablename__ = "discovery_candidates"
    __table_args__ = (
        UniqueConstraint("ats", "ats_token", name="uq_discovery_ats_token"),
        Index("ix_discovery_status", "status", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    ats: Mapped[str] = mapped_column(String(30))
    ats_token: Mapped[str] = mapped_column(String(255))
    discovered_via: Mapped[str] = mapped_column(String(50))  # commoncrawl | github | ...
    source_url: Mapped[str | None] = mapped_column(String(1000))  # the URL it came from
    name_hint: Mapped[str | None] = mapped_column(String(255))  # company name from the source
    status: Mapped[str] = mapped_column(String(20), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id", ondelete="SET NULL"))
