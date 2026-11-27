"""Load, create and pre-fill the user's matching settings (the `settings` table)."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import UserSettings
from app.profile import CandidateProfile
from app.schemas import DealBreakers, Notifications, ScoreWeights


def get_or_create(db: Session, user_id: int) -> UserSettings:
    row = db.scalar(select(UserSettings).where(UserSettings.user_id == user_id))
    if row is None:
        row = UserSettings(
            user_id=user_id,
            deal_breakers=DealBreakers().model_dump(),
            mode="balanced",
            weights=ScoreWeights().model_dump(),
            notifications=Notifications().model_dump(),
            user_edited=False,
        )
        db.add(row)
        db.flush()
    return row


def defaults_from_profile(profile: CandidateProfile) -> DealBreakers:
    """Suggested deal-breakers for the setup wizard, based on what the resume says."""
    rules = DealBreakers()
    if profile.contact.location:
        rules.location.locations = [profile.contact.location]
    if profile.needs_sponsorship is not None:
        rules.sponsorship.needs_sponsorship = profile.needs_sponsorship
    return rules


def prefill_from_profile(db: Session, user_id: int, profile: CandidateProfile) -> None:
    """Fill deal-breakers from a new resume, unless the user has already saved their own."""
    row = get_or_create(db, user_id)
    if not row.user_edited:
        row.deal_breakers = defaults_from_profile(profile).model_dump()


def notifications(row: UserSettings) -> Notifications:
    return Notifications.model_validate(row.notifications or {})
