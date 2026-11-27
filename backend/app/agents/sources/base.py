"""What every collector returns: a list of validated `RawPosting`s."""

import logging
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError, field_validator

log = logging.getLogger(__name__)

EmploymentType = Literal["full_time", "part_time", "contract", "internship"]

# Where a posting came from. ATS sources are a company's own board; the rest are feeds
# (aggregator APIs and community lists) that cover many companies at once.
ATS_SOURCES = ("greenhouse", "lever", "ashby", "workday", "smartrecruiters", "workable")
FEED_SOURCES = ("adzuna", "jooble", "usajobs", "github_newgrad")
Source = Literal[
    "greenhouse", "lever", "ashby", "workday", "smartrecruiters", "workable",
    "adzuna", "jooble", "usajobs", "github_newgrad", "career_page",
]  # fmt: skip


class RawPosting(BaseModel):
    """One posting as a source gave it, mapped to our field names. Not yet deduplicated.

    Only the fields a source actually set are saved (`model_dump(exclude_unset=True)`), so
    a "listing only" posting (Workday without its detail call) keeps the stored description.
    """

    source: Source
    external_id: str = Field(min_length=1, max_length=255)
    company_name: str = Field(min_length=1)
    title: str = Field(min_length=1, max_length=500)
    location: str | None = None
    remote: bool | None = None
    employment_type: EmploymentType | None = None
    salary_min: int | None = None
    salary_max: int | None = None
    salary_currency: str | None = None
    description: str = ""
    apply_url: str | None = None
    posted_at: datetime | None = None

    @field_validator("title", "location", mode="before")
    @classmethod
    def _strip(cls, v: Any) -> Any:
        return v.strip() if isinstance(v, str) else v

    @field_validator("location")
    @classmethod
    def _cap_location(cls, v: str | None) -> str | None:
        """Some boards list dozens of cities in one string; keep it within the column."""
        return v[:497] + "..." if v and len(v) > 500 else v

    @field_validator("posted_at")
    @classmethod
    def _utc(cls, v: datetime | None) -> datetime | None:
        """Store every time in UTC (Greenhouse sends local offsets like -05:00)."""
        if v is None:
            return None
        return v.replace(tzinfo=UTC) if v.tzinfo is None else v.astimezone(UTC)


def employment_type(raw: str | None) -> EmploymentType | None:
    """'Full-time', 'Full Time', 'Intern'... -> our four values (None if unknown)."""
    if not raw:
        return None
    s = raw.lower().replace("-", " ").replace("_", " ")
    if "intern" in s:
        return "internship"
    if "part time" in s:
        return "part_time"
    if "contract" in s or "temporary" in s or "freelance" in s:
        return "contract"
    if "full time" in s or "permanent" in s or "regular" in s:
        return "full_time"
    return None


def year_salary(min_: Any, max_: Any) -> tuple[int | None, int | None]:
    """Whole-number yearly salary bounds; anything non-numeric becomes None."""

    def num(v: Any) -> int | None:
        return int(v) if isinstance(v, int | float) and v > 0 else None

    return num(min_), num(max_)


def mentions_remote(location: str | None) -> bool | None:
    return True if location and "remote" in location.lower() else None


def validate_all(items: Iterable[dict[str, Any]], source: str) -> list[RawPosting]:
    """Validate each posting; skip (and log) the odd broken one instead of failing the board."""
    postings: list[RawPosting] = []
    for item in items:
        try:
            postings.append(RawPosting.model_validate(item))
        except ValidationError as exc:
            log.warning("%s: skipping invalid posting %s: %s", source, item.get("external_id"), exc)
    return postings
