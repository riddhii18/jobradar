from fastapi import APIRouter

from app.api.deps import DB, CurrentUser
from app.preferences import get_or_create
from app.schemas import SettingsOut, SettingsUpdate

router = APIRouter(prefix="/api/settings", tags=["settings"])


@router.get("", response_model=SettingsOut)
def get_settings(db: DB, user: CurrentUser):
    row = get_or_create(db, user.id)
    db.commit()
    return row


@router.patch("", response_model=SettingsOut)
def update_settings(body: SettingsUpdate, db: DB, user: CurrentUser):
    """Save deal-breakers, mode, weights or notification preferences. After a matching
    change, new resumes no longer pre-fill the rules, and existing matches are re-checked
    in the background (filters + scores only, no models)."""
    from app.worker import refilter_matches  # lazy, like the runs API

    row = get_or_create(db, user.id)
    if body.deal_breakers is not None:
        row.deal_breakers = body.deal_breakers.model_dump()
    if body.mode is not None:
        row.mode = body.mode
    if body.weights is not None:
        row.weights = body.weights.model_dump()
    if body.notifications is not None:
        row.notifications = body.notifications.model_dump()
    if body.use_learned_weights is not None:
        row.use_learned_weights = body.use_learned_weights
    matching_changed = any(v is not None for v in (body.deal_breakers, body.mode, body.weights))
    if matching_changed:
        row.user_edited = True
    db.commit()
    if matching_changed or body.use_learned_weights is not None:
        refilter_matches.delay(user.id)
    return row
