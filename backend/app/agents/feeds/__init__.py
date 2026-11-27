"""Feeds: sources that cover many companies at once, polled once a day.

- github_newgrad: community new-grad lists on GitHub (no key)
- adzuna, jooble, usajobs: job search APIs (free keys the owner adds to .env; a feed
  without its key is skipped)

Each feed module has `collect(client, search) -> list[RawPosting]`. Search APIs use the
active resume's `search_queries` and the location settings (`Search`). Postings go through
the Organizer (`organize_feed`), and every apply link goes through Discovery, so a job in a
feed usually leads to its company's own board being added.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.feeds import adzuna, github_newgrad, jooble, usajobs
from app.agents.sources.base import RawPosting
from app.config import Settings, get_settings
from app.http.polite_fetch import PoliteClient
from app.models import Resume, UserSettings
from app.profile import apply_overrides
from app.schemas import DealBreakers

log = logging.getLogger(__name__)


@dataclass
class Search:
    """What the search APIs look for."""

    queries: list[str] = field(default_factory=list)
    locations: list[str] = field(default_factory=list)  # empty = anywhere (country-wide)


@dataclass(frozen=True)
class Feed:
    name: str  # also the jobs.source value
    via: str  # discovered_via for the boards its links lead to
    complete: bool  # lists every open job (True) or search results (False)
    collect: Callable[[PoliteClient, Search], list[RawPosting]]
    configured: Callable[[Settings], bool]


FEEDS: dict[str, Feed] = {
    "github_newgrad": Feed(
        "github_newgrad", "github", True, github_newgrad.collect,
        lambda s: s.github_newgrad_enabled,
    ),
    "adzuna": Feed(
        "adzuna", "aggregator", False, adzuna.collect,
        lambda s: bool(s.adzuna_app_id and s.adzuna_app_key),
    ),
    "jooble": Feed("jooble", "aggregator", False, jooble.collect, lambda s: bool(s.jooble_api_key)),
    "usajobs": Feed(
        "usajobs", "aggregator", False, usajobs.collect,
        lambda s: bool(s.usajobs_api_key and s.usajobs_email),
    ),
}  # fmt: skip


def configured_feeds() -> list[Feed]:
    settings = get_settings()
    return [f for f in FEEDS.values() if f.configured(settings)]


def search_context(db: Session) -> Search:
    """Queries from the active parsed resume (search_queries, else target roles), locations
    from the deal-breaker settings. No resume yet = no queries (search feeds then skip)."""
    resume = db.scalar(select(Resume).where(Resume.is_active, Resume.status == "parsed"))
    if resume is None:
        return Search()
    try:
        profile = apply_overrides(resume.parsed_profile or {}, resume.overrides or {})
    except ValueError:
        log.warning("feeds: active resume profile is invalid; no search queries")
        return Search()
    queries = profile.search_queries or profile.target_roles
    row = db.scalar(select(UserSettings).where(UserSettings.user_id == resume.user_id))
    rules = DealBreakers.model_validate(row.deal_breakers) if row else DealBreakers()
    limit = get_settings().feed_max_queries
    return Search(
        queries=list(dict.fromkeys(q.strip() for q in queries if q.strip()))[:limit],
        locations=[loc for loc in rules.location.locations if loc.strip()][:2],
    )
