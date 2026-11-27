"""Web push: the PWA subscribes here, and Settings can send a test notification."""

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.agents import notifier
from app.api.deps import DB, CurrentUser
from app.config import get_settings
from app.db import utcnow
from app.models import PushSubscription

router = APIRouter(prefix="/api/push", tags=["push"])


class PushConfig(BaseModel):
    configured: bool  # VAPID keys are set on the server
    public_key: str  # applicationServerKey for pushManager.subscribe()
    subscriptions: int


class Keys(BaseModel):
    p256dh: str = Field(min_length=10, max_length=255)
    auth: str = Field(min_length=8, max_length=255)


class SubscriptionIn(BaseModel):
    """The browser's PushSubscription.toJSON(), as the service worker gives it."""

    endpoint: str = Field(min_length=10, max_length=1000)
    keys: Keys


class EndpointIn(BaseModel):
    endpoint: str = Field(min_length=10, max_length=1000)


@router.get("/config", response_model=PushConfig)
def config(db: DB, user: CurrentUser):
    s = get_settings()
    count = len(
        db.scalars(select(PushSubscription.id).where(PushSubscription.user_id == user.id)).all()
    )
    return PushConfig(
        configured=s.push_configured(), public_key=s.vapid_public_key, subscriptions=count
    )


@router.post("/subscribe", status_code=status.HTTP_204_NO_CONTENT)
def subscribe(body: SubscriptionIn, db: DB, user: CurrentUser):
    if not notifier.valid_endpoint(body.endpoint):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown push service")
    sub = db.scalar(select(PushSubscription).where(PushSubscription.endpoint == body.endpoint))
    if sub is None:
        sub = PushSubscription(endpoint=body.endpoint)
        db.add(sub)
    sub.user_id = user.id
    sub.p256dh, sub.auth = body.keys.p256dh, body.keys.auth
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/unsubscribe", status_code=status.HTTP_204_NO_CONTENT)
def unsubscribe(body: EndpointIn, db: DB, user: CurrentUser):
    sub = db.scalar(
        select(PushSubscription).where(
            PushSubscription.endpoint == body.endpoint, PushSubscription.user_id == user.id
        )
    )
    if sub is not None:
        db.delete(sub)
        db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/test", response_model=dict)
def test_push(db: DB, user: CurrentUser):
    """Send "Notifications work" to every subscribed device of mine."""
    if not get_settings().push_configured():
        raise HTTPException(status.HTTP_409_CONFLICT, "Push keys are not set on the server")
    payload = {"title": "JobRadar", "body": "Notifications work.", "url": "/settings"}
    result = notifier.send_all(db, user.id, payload, utcnow())
    return {"sent": result.sent, "removed": result.removed, "failed": result.failed}
