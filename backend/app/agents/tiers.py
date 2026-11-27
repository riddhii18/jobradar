"""Tiered polling: poll busy or interesting boards often and quiet ones rarely.

  Tier 1  every run   watched companies, or ones with a Strong/Possible match in 14 days
  Tier 2  daily       a job posted (or first seen, after the first poll) in 30 days
  Tier 3  weekly      everything else (new discoveries start here)

`recompute_tiers` runs after every run (once matches are fresh). The orchestrator polls a
board only when `is_due`: its tier's interval has passed since `last_polled_at`. With
thousands of boards that keeps a run to the few hundred that matter, and the weekly sweep
still notices when a quiet company starts hiring (it then moves up to tier 2).

The intervals are a bit under a day / a week, so a daily schedule that fires a few minutes
early still polls tier-2 boards.
"""

from collections import Counter
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import ensure_utc
from app.models import Company, Job, Match

TIER_INTERVAL = {1: timedelta(0), 2: timedelta(hours=20), 3: timedelta(days=6, hours=20)}
MATCH_WINDOW = timedelta(days=14)
ACTIVITY_WINDOW = timedelta(days=30)
FIRST_POLL_GRACE = timedelta(days=1)


def is_due(company: Company, now: datetime) -> bool:
    if company.last_polled_at is None:
        return True
    interval = TIER_INTERVAL.get(company.tier, TIER_INTERVAL[3])
    return now - ensure_utc(company.last_polled_at) >= interval


def recompute_tiers(db: Session, now: datetime) -> dict[int, int]:
    """Set every company's tier from its watch flag, recent matches and recent jobs.
    Returns {tier: number of companies}. Commits."""
    good_match = set(
        db.scalars(
            select(Job.company_id)
            .join(Match, Match.job_id == Job.id)
            .where(
                Job.company_id.is_not(None),
                Match.label.in_(("strong", "possible")),
                Match.updated_at >= now - MATCH_WINDOW,
            )
            .distinct()
        )
    )
    since = now - ACTIVITY_WINDOW
    # Newest posting date per company, and, for jobs without one, when we first saw them.
    newest_posted = dict(
        db.execute(
            select(Job.company_id, func.max(Job.posted_at))
            .where(Job.company_id.is_not(None))
            .group_by(Job.company_id)
        ).all()
    )
    newest_seen = dict(
        db.execute(
            select(Job.company_id, func.max(Job.first_seen_at))
            .where(Job.company_id.is_not(None), Job.posted_at.is_(None))
            .group_by(Job.company_id)
        ).all()
    )
    counts: Counter[int] = Counter()
    for company in db.scalars(select(Company)):
        posted = newest_posted.get(company.id)
        seen = newest_seen.get(company.id)
        # A job we first saw counts as activity only after the board's first poll: on the
        # first poll every job is "first seen", which says nothing about the company.
        seen_new = seen is not None and ensure_utc(seen) >= max(
            since, ensure_utc(company.created_at) + FIRST_POLL_GRACE
        )
        if company.watch or company.id in good_match:
            tier = 1
        elif (posted is not None and ensure_utc(posted) >= since) or seen_new:
            tier = 2
        else:
            tier = 3
        if company.tier != tier:
            company.tier = tier
        counts[tier] += 1
    db.commit()
    return dict(counts)


def registry_counts(db: Session) -> dict[str, Any]:
    """Size of the company registry: enabled boards by tier, ATS and how they were found.
    Saved in each run's stats, so the Insights page can show it over time."""

    def by(column) -> dict[str, int]:
        rows = db.execute(
            select(column, func.count(Company.id)).where(Company.enabled).group_by(column)
        ).all()
        return {str(key): count for key, count in sorted(rows, key=lambda r: str(r[0]))}

    return {
        "total": db.scalar(select(func.count(Company.id))) or 0,
        "enabled": db.scalar(select(func.count(Company.id)).where(Company.enabled)) or 0,
        "by_tier": by(Company.tier),
        "by_ats": by(Company.ats),
        "by_discovered_via": by(Company.discovered_via),
    }
