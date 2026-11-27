from datetime import datetime

from sqlalchemy import Boolean, DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class Schedule(TimestampMixin, Base):
    """When to run the job search, as a cron expression in the user's time zone."""

    __tablename__ = "schedules"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    cron: Mapped[str] = mapped_column(String(100))  # e.g. "0 8,18 * * *"
    timezone: Mapped[str] = mapped_column(String(64), default="America/New_York")
    scope: Mapped[str] = mapped_column(String(50), default="all")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
