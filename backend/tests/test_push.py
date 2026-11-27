"""Web push: subscriptions API, quiet hours, and the Notifier with pywebpush mocked."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from pywebpush import WebPushException
from sqlalchemy import select

from app.agents import notifier
from app.agents.notifier import in_quiet_hours, valid_endpoint
from app.cli import vapid_keys
from app.config import get_settings
from app.db import SessionLocal
from app.models import Job, JobStatus, Match, PushSubscription, Resume, User
from app.preferences import get_or_create
from app.schemas import Notifications
from tests.files import SAMPLE_PROFILE

APPLE = "https://web.push.apple.com/QGm1abc"
GOOGLE = "https://fcm.googleapis.com/fcm/send/xyz"
KEYS = {"p256dh": "BNcRdreALRFXTkOOUHK1EtK2wtaz5Ry4YfYCA", "auth": "tBHItJI5svbpez7KI4CCXg"}


class FakeWebPush:
    """pywebpush.webpush stand-in: records calls; endpoints in `fail` answer that code."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.fail: dict[str, int] = {}

    def __call__(self, subscription_info, data, **kwargs):
        self.calls.append({"endpoint": subscription_info["endpoint"], "data": data, **kwargs})
        code = self.fail.get(subscription_info["endpoint"])
        if code:
            raise WebPushException("push failed", response=SimpleNamespace(status_code=code))


@pytest.fixture
def push(monkeypatch) -> FakeWebPush:
    fake = FakeWebPush()
    monkeypatch.setattr(notifier, "webpush", fake)
    public, private = vapid_keys()
    s = get_settings()
    monkeypatch.setattr(s, "vapid_public_key", public)
    monkeypatch.setattr(s, "vapid_private_key", SimpleNamespace(get_secret_value=lambda: private))
    monkeypatch.setattr(s, "vapid_subject", "mailto:test@example.com")
    return fake


def test_vapid_keys_have_the_browser_format():
    public, private = vapid_keys()
    assert len(public) == 87 and public.startswith("B")  # 65-byte uncompressed point
    assert len(private) == 43  # 32 bytes


@pytest.mark.parametrize(
    ("url", "ok"),
    [
        (APPLE, True),
        (GOOGLE, True),
        ("https://updates.push.services.mozilla.com/wpush/v2/x", True),
        ("http://fcm.googleapis.com/x", False),
        ("https://evil.example.com/fcm.googleapis.com", False),
        ("https://169.254.169.254/latest/meta-data", False),
    ],
)
def test_only_known_push_services(url, ok):
    assert valid_endpoint(url) is ok


@pytest.mark.parametrize(
    ("hour", "start", "end", "quiet"),
    [
        (23, "22:00", "07:00", True),
        (3, "22:00", "07:00", True),
        (7, "22:00", "07:00", False),
        (12, "22:00", "07:00", False),
        (13, "12:00", "14:00", True),
        (15, "12:00", "14:00", False),
    ],
)
def test_quiet_hours_in_my_time_zone(hour, start, end, quiet):
    prefs = Notifications(quiet_start=start, quiet_end=end, timezone="America/New_York")
    now = (
        datetime(2026, 11, 26, hour + 5, 30, tzinfo=UTC)
        if hour < 19
        else datetime(2026, 11, 27, hour - 19, 30, tzinfo=UTC)
    )  # New York is UTC-5 in November
    assert in_quiet_hours(prefs, now) is quiet
    assert in_quiet_hours(prefs.model_copy(update={"quiet_hours": False}), now) is False


def test_subscribe_unsubscribe_and_config(auth_client, push):
    cfg = auth_client.get("/api/push/config").json()
    assert cfg["configured"] is True and cfg["subscriptions"] == 0
    assert cfg["public_key"] == get_settings().vapid_public_key
    sub = {"endpoint": APPLE, "keys": KEYS}
    assert auth_client.post("/api/push/subscribe", json=sub).status_code == 204
    assert auth_client.post("/api/push/subscribe", json=sub).status_code == 204  # idempotent
    assert auth_client.get("/api/push/config").json()["subscriptions"] == 1
    bad = {"endpoint": "https://attacker.example/x", "keys": KEYS}
    assert auth_client.post("/api/push/subscribe", json=bad).status_code == 422
    r = auth_client.post("/api/push/test").json()
    assert r == {"sent": 1, "removed": 0, "failed": 0}
    assert push.calls[0]["vapid_claims"] == {"sub": "mailto:test@example.com"}
    assert auth_client.post("/api/push/unsubscribe", json={"endpoint": APPLE}).status_code == 204
    assert auth_client.get("/api/push/config").json()["subscriptions"] == 0


def test_push_api_needs_login(client):
    assert client.get("/api/push/config").status_code == 401


def seed(labels: list[str]) -> int:
    with SessionLocal() as db:
        user = db.scalar(select(User))
        resume = Resume(
            user_id=user.id, version=1, filename="r", file_path="r", content_type="x",
            status="parsed", parsed_profile=SAMPLE_PROFILE, overrides={}, is_active=True,
        )  # fmt: skip
        db.add(resume)
        db.flush()
        for i, label in enumerate(labels):
            job = Job(source="greenhouse", external_id=str(i), company_name="Acme",
                      title=f"Job {i}", description="", dedupe_hash=str(i))  # fmt: skip
            db.add(job)
            db.flush()
            db.add(Match(resume_id=resume.id, job_id=job.id, filter_result="pass",
                         final_score=90.0 - i, label=label))  # fmt: skip
        db.add(PushSubscription(user_id=user.id, endpoint=APPLE, **KEYS))
        db.add(PushSubscription(user_id=user.id, endpoint=GOOGLE, **KEYS))
        db.commit()
        return user.id


NOON = datetime(2026, 11, 26, 17, 0, tzinfo=UTC)  # 12:00 in New York
MIDNIGHT = datetime(2026, 11, 27, 5, 0, tzinfo=UTC)


def test_notifier_announces_new_strong_matches_once(push):
    user_id = seed(["strong", "strong", "possible", "low"])
    push.fail[GOOGLE] = 410  # that device unsubscribed
    with SessionLocal() as db:
        result = notifier.notify(db, user_id, NOON)
    assert result.as_dict() == {
        "strong": 2, "possible": 0, "sent": 1, "removed": 1, "failed": 0,
    }  # fmt: skip
    assert '"2 new strong matches\\nTop: Job 0 at Acme"' in push.calls[0]["data"]
    with SessionLocal() as db:
        assert [s.endpoint for s in db.scalars(select(PushSubscription))] == [APPLE]
        result = notifier.notify(db, user_id, NOON)  # nothing new since
    assert result.skipped == "nothing new" and len(push.calls) == 2


def test_possible_matches_when_turned_on_and_hidden_jobs_skipped(push):
    user_id = seed(["strong", "possible"])
    with SessionLocal() as db:
        row = get_or_create(db, user_id)
        row.notifications = Notifications(include_possible=True).model_dump()
        db.add(JobStatus(job_id=1, status="hidden"))
        db.commit()
        result = notifier.notify(db, user_id, NOON)
    assert (result.strong, result.possible, result.sent) == (0, 1, 2)
    assert "1 possible" in push.calls[0]["data"]


def test_quiet_hours_hold_the_push_until_later(push):
    user_id = seed(["strong"])
    with SessionLocal() as db:
        assert notifier.notify(db, user_id, MIDNIGHT).skipped == "quiet hours"
        assert push.calls == []
        assert notifier.notify(db, user_id, NOON).sent == 2


def test_every_device_failing_retries_next_run(push):
    user_id = seed(["strong"])
    push.fail = {APPLE: 500, GOOGLE: 503}
    with SessionLocal() as db:
        assert notifier.notify(db, user_id, NOON).failed == 2
        push.fail = {}
        assert notifier.notify(db, user_id, NOON).sent == 2


def test_without_keys_matches_are_marked_so_no_backlog(monkeypatch, push):
    user_id = seed(["strong"])
    monkeypatch.setattr(get_settings(), "vapid_public_key", "")
    with SessionLocal() as db:
        assert notifier.notify(db, user_id, NOON).skipped == "no VAPID keys"
        assert db.scalar(select(Match.notified_at)) is not None
    assert push.calls == []


def test_settings_api_saves_notifications_without_refiltering(auth_client, monkeypatch):
    from app import worker

    calls = []
    monkeypatch.setattr(worker.refilter_matches, "delay", lambda uid: calls.append(uid))
    body = {
        "notifications": {"quiet_start": "23:00", "quiet_end": "06:30", "include_possible": True}
    }
    out = auth_client.patch("/api/settings", json=body).json()
    assert out["notifications"]["quiet_start"] == "23:00"
    assert out["notifications"]["include_possible"] is True
    assert out["user_edited"] is False and calls == []
    bad = {"notifications": {"quiet_start": "25:00"}}
    assert auth_client.patch("/api/settings", json=bad).status_code == 422
