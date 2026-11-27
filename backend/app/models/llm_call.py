from sqlalchemy import Boolean, Float, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class LLMCall(TimestampMixin, Base):
    """One LLM request: what it was for, which model answered, tokens, cost and latency.

    The monthly spend cap sums `cost_usd` over this table.
    """

    __tablename__ = "llm_calls"
    __table_args__ = (Index("ix_llm_calls_created_at", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    purpose: Mapped[str] = mapped_column(String(50))  # e.g. "resume_reader"
    model: Mapped[str] = mapped_column(String(100))  # e.g. "gemini/gemini-3.1-flash-lite"
    provider: Mapped[str] = mapped_column(String(50))  # e.g. "gemini"
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    success: Mapped[bool] = mapped_column(Boolean)
    error: Mapped[str | None] = mapped_column(Text)
