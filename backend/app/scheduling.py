"""Pure scheduling logic (no database, no Celery), so it's easy to unit test."""

from datetime import datetime
from zoneinfo import ZoneInfo

from croniter import croniter

from app.db import ensure_utc


def next_run_after(cron: str, tz: str, after: datetime) -> datetime:
    """Next time the cron expression fires after `after`, evaluated in time zone `tz`."""
    local = ensure_utc(after).astimezone(ZoneInfo(tz))
    return croniter(cron, local).get_next(datetime)


def is_due(cron: str, tz: str, last_run_at: datetime, now: datetime) -> bool:
    """True if the schedule should have fired at least once since `last_run_at`."""
    return next_run_after(cron, tz, last_run_at) <= ensure_utc(now)
