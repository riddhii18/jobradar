from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db import utcnow
from app.models.base import Base, TimestampMixin


class RankingModel(Base):
    """One training of the 👍 predictor (app/agents/learning.py), kept even when rejected.

    The model is a logistic regression on standardised signals: `coefficients[i]` belongs
    to `features[i]`, and a job's z-score is (value - means[i]) / stds[i]. `learned_weights`
    is the final-score blend derived from it; it is used only if `accepted` (validation AUC
    beat the hand-set weights) and Settings → "Use learned weights" is on.
    """

    __tablename__ = "ranking_models"
    __table_args__ = (Index("ix_ranking_models_user_trained", "user_id", "trained_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    n_ratings: Mapped[int] = mapped_column(Integer)
    n_train: Mapped[int] = mapped_column(Integer)
    n_val: Mapped[int] = mapped_column(Integer)
    features: Mapped[list[str]] = mapped_column(JSON)
    coefficients: Mapped[list[float]] = mapped_column(JSON)
    intercept: Mapped[float] = mapped_column(Float)
    means: Mapped[list[float]] = mapped_column(JSON)
    stds: Mapped[list[float]] = mapped_column(JSON)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSON)  # AUCs, class counts
    hand_weights: Mapped[dict[str, float]] = mapped_column(JSON)
    learned_weights: Mapped[dict[str, float] | None] = mapped_column(JSON)
    accepted: Mapped[bool] = mapped_column(Boolean)
    reason: Mapped[str] = mapped_column(Text)  # why it was (not) accepted
    trained_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class EvalRun(TimestampMixin, Base):
    """One matching eval (scripts/eval_matching.py): precision@k and nDCG@k per stage.

    `metrics` = {stage: {"precision": p, "ndcg": n, "scored": count}} for the stages
    retrieval, rerank, llm and final. `source` is the labels file name or "feedback".
    """

    __tablename__ = "eval_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    resume_id: Mapped[int | None] = mapped_column(ForeignKey("resumes.id", ondelete="SET NULL"))
    source: Mapped[str] = mapped_column(String(100))
    n_labels: Mapped[int] = mapped_column(Integer)
    n_relevant: Mapped[int] = mapped_column(Integer)
    k: Mapped[int] = mapped_column(Integer)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSON)
