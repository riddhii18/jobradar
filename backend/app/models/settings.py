from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db import utcnow
from app.models.base import Base


class UserSettings(Base):
    """Matching preferences: deal-breaker rules, matching mode and score weights.

    The JSON columns hold the Pydantic shapes in `app.schemas` (DealBreakers, ScoreWeights,
    Notifications),
    so new rule fields don't need a migration.
    """

    __tablename__ = "settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    deal_breakers: Mapped[dict[str, Any]] = mapped_column(JSON)
    mode: Mapped[str] = mapped_column(String(20), default="balanced")
    weights: Mapped[dict[str, Any]] = mapped_column(JSON)
    notifications: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # Notifications
    # False until the user saves settings; until then each new resume re-fills the defaults.
    user_edited: Mapped[bool] = mapped_column(Boolean, default=False)
    # M9: rank with the learned weights (when a model was accepted) instead of `weights`.
    use_learned_weights: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
