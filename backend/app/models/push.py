from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class PushSubscription(TimestampMixin, Base):
    """One browser/device that agreed to receive web push (the PWA on my phone, a laptop).

    `endpoint` is the push service URL the browser gave us (Apple, Google, Mozilla);
    `p256dh` and `auth` are the keys used to encrypt each message for that device. The
    Notifier deletes a row when the push service answers 404/410 (the device unsubscribed).
    """

    __tablename__ = "push_subscriptions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    endpoint: Mapped[str] = mapped_column(String(1000), unique=True)
    p256dh: Mapped[str] = mapped_column(String(255))
    auth: Mapped[str] = mapped_column(String(255))
    user_agent: Mapped[str | None] = mapped_column(String(500))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
