"""Notifier agent: at the end of a run, one web push like "3 new strong matches".

Web push in three lines: the PWA asks the browser for a subscription (an endpoint URL at
Apple/Google/Mozilla's push service plus two keys) and gives it to us; we encrypt a small
JSON message for that device and POST it to the endpoint, signed with our VAPID key so
the push service knows it comes from us; the service worker on the phone shows it.
`pywebpush` does the encryption and signing.

Rules:
- Counts matches labelled Strong (and Possible, if I turned that on) that were never
  announced (`matches.notified_at` is empty), for active, visible jobs.
- Quiet hours (Settings, in my time zone): nothing is sent and nothing is marked, so the
  next run outside quiet hours announces them.
- No push keys or no subscribed device: the matches are marked anyway, so turning push on
  later doesn't announce a backlog of hundreds.
- A subscription the push service answers 404/410 for (unsubscribed, app removed) is
  deleted; other errors are logged and the subscription kept.
"""

import json
import logging
from dataclasses import asdict, dataclass
from datetime import datetime, time
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from pywebpush import WebPushException, webpush
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.agents.matcher import pipeline
from app.config import get_settings
from app.models import Job, JobStatus, Match, PushSubscription, User
from app.preferences import get_or_create, notifications
from app.schemas import Notifications

log = logging.getLogger(__name__)

PUSH_TTL_SECONDS = 12 * 3600  # the push service may hold the message this long
# The browser's push services. Subscriptions must point at one of these, so the server
# never POSTs to an arbitrary URL someone stored (a small SSRF guard).
PUSH_HOST_SUFFIXES = (
    "push.apple.com",  # Safari / iOS 16.4+ Home Screen apps
    "fcm.googleapis.com",  # Chrome, Edge (Android and desktop)
    "push.services.mozilla.com",  # Firefox
    "notify.windows.com",  # legacy Edge
)


@dataclass
class NotifyResult:
    strong: int = 0
    possible: int = 0
    sent: int = 0
    removed: int = 0
    failed: int = 0
    skipped: str | None = None

    def as_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v is not None}


def valid_endpoint(url: str) -> bool:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and any(
        host == s or host.endswith("." + s) for s in PUSH_HOST_SUFFIXES
    )


def _hhmm(value: str) -> time:
    hours, minutes = value.split(":")
    return time(int(hours), int(minutes))


def in_quiet_hours(prefs: Notifications, now: datetime) -> bool:
    """True inside [quiet_start, quiet_end) in my time zone. 22:00-07:00 wraps midnight."""
    if not prefs.quiet_hours:
        return False
    local = now.astimezone(ZoneInfo(prefs.timezone)).time()
    start, end = _hhmm(prefs.quiet_start), _hhmm(prefs.quiet_end)
    if start == end:
        return False
    if start < end:
        return start <= local < end
    return local >= start or local < end


def message(strong: int, possible: int, top: str | None) -> dict:
    parts = []
    if strong:
        parts.append(f"{strong} new strong match{'es' if strong != 1 else ''}")
    if possible:
        parts.append(f"{possible} possible")
    body = " + ".join(parts)
    if top:
        body += f"\nTop: {top}"
    url = "/?label=strong" if strong else "/?label=possible"
    return {"title": "JobRadar", "body": body, "url": url, "tag": "new-matches"}


def send(db: Session, sub: PushSubscription, payload: dict, now: datetime) -> str:
    """Send one push. Returns "sent", "removed" (gone for good) or "failed"."""
    s = get_settings()
    assert s.vapid_private_key is not None
    try:
        webpush(
            subscription_info={
                "endpoint": sub.endpoint,
                "keys": {"p256dh": sub.p256dh, "auth": sub.auth},
            },
            data=json.dumps(payload),
            vapid_private_key=s.vapid_private_key.get_secret_value(),
            vapid_claims={"sub": s.vapid_subject},
            ttl=PUSH_TTL_SECONDS,
            timeout=15,
        )
    except WebPushException as exc:
        code = getattr(exc.response, "status_code", None)
        if code in (404, 410):
            db.delete(sub)
            return "removed"
        log.warning("push to %s failed: %s", urlsplit(sub.endpoint).hostname, exc)
        return "failed"
    sub.last_success_at = now
    return "sent"


def send_all(db: Session, user_id: int, payload: dict, now: datetime) -> NotifyResult:
    result = NotifyResult()
    subs = db.scalars(select(PushSubscription).where(PushSubscription.user_id == user_id)).all()
    for sub in subs:
        outcome = send(db, sub, payload, now)
        setattr(result, outcome, getattr(result, outcome) + 1)
    db.commit()
    return result


def new_matches(db: Session, resume_id: int, labels: tuple[str, ...]) -> list[tuple[Match, Job]]:
    not_hidden_by_me = or_(JobStatus.status.is_(None), JobStatus.status != "hidden")
    rows = db.execute(
        select(Match, Job)
        .join(Job, Job.id == Match.job_id)
        .outerjoin(JobStatus, JobStatus.job_id == Job.id)
        .where(
            Match.resume_id == resume_id,
            Match.label.in_(labels),
            Match.notified_at.is_(None),
            Job.active,
            Job.duplicate_of_id.is_(None),
            Job.resolved_job_id.is_(None),
            not_hidden_by_me,
        )
        .order_by(Match.final_score.desc())
    ).all()
    return [(m, j) for m, j in rows]


def notify(db: Session, user_id: int, now: datetime) -> NotifyResult:
    """Announce new matches for one user. Commits."""
    row = get_or_create(db, user_id)
    prefs = notifications(row)
    resume = pipeline.active_resume(db, user_id)
    if resume is None:
        return NotifyResult(skipped="no resume")
    labels = ("strong", "possible") if prefs.include_possible else ("strong",)
    found = new_matches(db, resume.id, labels)
    strong = sum(m.label == "strong" for m, _ in found)
    possible = len(found) - strong
    if not found:
        return NotifyResult(skipped="nothing new")
    if prefs.enabled and in_quiet_hours(prefs, now):
        return NotifyResult(strong, possible, skipped="quiet hours")  # announced later

    result = NotifyResult(strong, possible)
    has_subs = db.scalar(select(PushSubscription.id).where(PushSubscription.user_id == user_id))
    if not prefs.enabled:
        result.skipped = "turned off"
    elif not get_settings().push_configured():
        result.skipped = "no VAPID keys"
    elif not has_subs:
        result.skipped = "no subscribed device"
    else:
        _, top_job = found[0]
        top = f"{top_job.title} at {top_job.company_name}"
        sent = send_all(db, user_id, message(strong, possible, top), now)
        result.sent, result.removed, result.failed = sent.sent, sent.removed, sent.failed
        if result.sent == 0 and result.failed:
            return result  # every device failed: try again next run
    for match, _ in found:
        match.notified_at = now
    db.commit()
    return result


def notify_all(db: Session, now: datetime) -> NotifyResult:
    """Every user with a resume (in practice, me). Sums the results."""
    total = NotifyResult()
    skipped: list[str] = []
    for user_id in db.scalars(select(User.id)):
        r = notify(db, user_id, now)
        for key in ("strong", "possible", "sent", "removed", "failed"):
            setattr(total, key, getattr(total, key) + getattr(r, key))
        if r.skipped:
            skipped.append(r.skipped)
    total.skipped = ", ".join(skipped) or None
    return total
