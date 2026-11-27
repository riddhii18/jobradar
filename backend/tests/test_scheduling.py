from datetime import UTC, datetime

from app.scheduling import is_due, next_run_after

NY = "America/New_York"


def test_next_run_uses_the_schedule_time_zone():
    # 8am New York in winter (EST, UTC-5) is 13:00 UTC
    after = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    nxt = next_run_after("0 8 * * *", NY, after)
    assert nxt.astimezone(UTC) == datetime(2026, 12, 1, 13, 0, tzinfo=UTC)


def test_due_only_after_the_cron_time_passes():
    last = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    assert not is_due("0 8 * * *", NY, last, datetime(2026, 12, 1, 12, 59, tzinfo=UTC))
    assert is_due("0 8 * * *", NY, last, datetime(2026, 12, 1, 13, 0, tzinfo=UTC))


def test_naive_datetimes_are_treated_as_utc():
    last = datetime(2026, 12, 1, 12, 0)  # naive, as SQLite returns it
    assert is_due("0 8 * * *", NY, last, datetime(2026, 12, 1, 13, 1, tzinfo=UTC))
