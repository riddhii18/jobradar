from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import utcnow
from app.models.base import Base, TimestampMixin


class Match(TimestampMixin, Base):
    """How well one job fits one resume version, stage by stage (see app/agents/matcher/).

    All scores are 0-100. `final_score` is set only for jobs in the current top-K; jobs
    hidden by a deal-breaker have label "hidden" and keep the reason in `filter_reason`.
    """

    __tablename__ = "matches"
    __table_args__ = (
        UniqueConstraint("resume_id", "job_id", name="uq_matches_resume_job"),
        Index("ix_matches_resume_final", "resume_id", "final_score"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    resume_id: Mapped[int] = mapped_column(ForeignKey("resumes.id", ondelete="CASCADE"))
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"))
    filter_result: Mapped[str] = mapped_column(String(10))  # "pass" | "hidden"
    filter_reason: Mapped[str | None] = mapped_column(Text)  # why hidden, or soft-rule notes
    filter_penalty: Mapped[float] = mapped_column(Float, default=0.0)  # soft-rule points off
    retrieval_score: Mapped[float | None] = mapped_column(Float)
    # The retrieval parts, 0-100 (M9: signals for the learned weights and the eval).
    keyword_score: Mapped[float | None] = mapped_column(Float)
    semantic_score: Mapped[float | None] = mapped_column(Float)
    skill_score: Mapped[float | None] = mapped_column(Float)
    rerank_score: Mapped[float | None] = mapped_column(Float)
    llm_result: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # a MatchJudgement
    taste_score: Mapped[float | None] = mapped_column(Float)
    final_score: Mapped[float | None] = mapped_column(Float)
    label: Mapped[str | None] = mapped_column(String(20))  # strong | possible | low | hidden
    is_stretch: Mapped[bool] = mapped_column(Boolean, default=False)
    is_ai_pick: Mapped[bool] = mapped_column(Boolean, default=False)
    is_explore: Mapped[bool] = mapped_column(Boolean, default=False)  # an exploration slot
    explore_role: Mapped[str | None] = mapped_column(String(255))  # related role it matched
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # push sent
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    @property
    def flags(self) -> list[str]:
        names = (("stretch", self.is_stretch), ("ai_pick", self.is_ai_pick))
        return [name for name, on in names if on] + (["explore"] if self.is_explore else [])


class JudgeCache(TimestampMixin, Base):
    """LLM judgements cached per (resume version, job dedupe hash): each pair costs one call,
    and duplicate copies of a job (same hash) share it."""

    __tablename__ = "judge_cache"
    __table_args__ = (UniqueConstraint("resume_id", "dedupe_hash", name="uq_judge_cache_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    resume_id: Mapped[int] = mapped_column(ForeignKey("resumes.id", ondelete="CASCADE"))
    dedupe_hash: Mapped[str] = mapped_column(String(40))
    result: Mapped[dict[str, Any]] = mapped_column(JSON)


FEEDBACK_REASONS = ("too_senior", "not_interested_field", "company", "location", "other")


class Feedback(TimestampMixin, Base):
    """A thumbs up or down on a job. A new rating replaces the old one for that job."""

    __tablename__ = "feedback"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), unique=True)
    thumb: Mapped[str] = mapped_column(String(4))  # "up" | "down"
    reason: Mapped[str | None] = mapped_column(String(30))  # one of FEEDBACK_REASONS (downs)
    # The job's signals when rated (app/agents/learning.py), before the rating moved my
    # taste profile, so the learner doesn't see its own answer.
    signals: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class JobStatus(Base):
    """What I did with a job: saved, applied or hidden (hidden = removed from my feed)."""

    __tablename__ = "job_status"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), unique=True)
    status: Mapped[str] = mapped_column(String(20))
    notes: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class LinkedInHelper(TimestampMixin, Base):
    """Prepared Easy-Apply answers for one LinkedIn-only job (an `EasyApplyHelp`), generated
    once per (resume version, job) and reused. Pasting a fuller description clears it."""

    __tablename__ = "linkedin_helpers"
    __table_args__ = (UniqueConstraint("resume_id", "job_id", name="uq_linkedin_helpers_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    resume_id: Mapped[int] = mapped_column(ForeignKey("resumes.id", ondelete="CASCADE"))
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"))
    result: Mapped[dict[str, Any]] = mapped_column(JSON)
