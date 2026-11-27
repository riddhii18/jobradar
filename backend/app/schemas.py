"""Request and response shapes for the API (validated by Pydantic)."""

from datetime import datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from croniter import croniter
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    email: str
    # False in laptop mode, so the app hides "Sign out".
    login_required: bool = True


def _check_cron(value: str) -> str:
    if not croniter.is_valid(value):
        raise ValueError("not a valid cron expression, e.g. '0 8,18 * * *'")
    return value


def _check_timezone(value: str) -> str:
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError("unknown time zone, e.g. 'America/New_York'") from exc
    return value


class ScheduleIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    cron: str
    timezone: str = "America/New_York"
    scope: str = "all"
    enabled: bool = True

    @field_validator("cron")
    @classmethod
    def _cron(cls, v: str) -> str:
        return _check_cron(v)

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str) -> str:
        return _check_timezone(v)


class ScheduleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    cron: str | None = None
    timezone: str | None = None
    scope: str | None = None
    enabled: bool | None = None

    @field_validator("cron")
    @classmethod
    def _cron(cls, v: str | None) -> str | None:
        return None if v is None else _check_cron(v)

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str | None) -> str | None:
        return None if v is None else _check_timezone(v)


class ScheduleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    cron: str
    timezone: str
    scope: str
    enabled: bool
    last_run_at: datetime | None


class RunNowIn(BaseModel):
    scope: str = "all"


class RunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    schedule_id: int | None
    trigger: str
    scope: str
    status: str
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    error: str | None
    stats: dict[str, Any]


class AgentRunOut(BaseModel):
    """One agent task inside a run, for the Runs screen (e.g. a failing collector)."""

    model_config = ConfigDict(from_attributes=True)
    id: int
    agent: str
    target: str | None
    status: str
    duration_ms: int | None
    items_in: int | None
    items_out: int | None
    error: str | None
    created_at: datetime


# ---------- Resumes ----------


class ResumeOut(BaseModel):
    """A resume version. `profile` is the parsed profile with the user's overrides applied."""

    id: int
    version: int
    filename: str
    content_type: str
    status: str
    error: str | None
    is_active: bool
    created_at: datetime
    parsed_at: datetime | None
    parsed_profile: dict[str, Any] | None
    overrides: dict[str, Any]
    profile: dict[str, Any] | None
    has_embedding: bool


class OverridesIn(BaseModel):
    """Top-level CandidateProfile fields to replace, e.g. {"target_roles": [...]}.

    Sending a new set replaces the previous overrides; {} clears them.
    """

    overrides: dict[str, Any]


# ---------- Settings: deal-breakers, matching mode, score weights ----------

Strictness = Literal["hard", "soft"]  # hard = hide the job, soft = lower its score
JobType = Literal["full_time", "part_time", "contract", "internship"]
MatchMode = Literal["focused", "balanced", "explore"]


class LevelRule(BaseModel):
    stretch_years: int = Field(2, ge=0, le=5, description="Keep jobs asking up to N more years")
    strictness: Strictness = "hard"


class JobTypeRule(BaseModel):
    allowed: list[JobType] = Field(default_factory=lambda: ["full_time"], min_length=1)
    strictness: Strictness = "hard"


class LocationRule(BaseModel):
    locations: list[str] = Field(default_factory=list, description="Empty = anywhere")
    remote_ok: bool = True
    hybrid_ok: bool = True
    onsite_ok: bool = True
    strictness: Strictness = "soft"

    @model_validator(mode="after")
    def _some_work_mode(self) -> "LocationRule":
        if not (self.remote_ok or self.hybrid_ok or self.onsite_ok):
            raise ValueError("allow at least one of remote, hybrid or onsite")
        return self


class SponsorshipRule(BaseModel):
    needs_sponsorship: bool = False
    keep_unspecified: bool = True  # keep jobs that don't mention sponsorship
    strictness: Strictness = "hard"


class ExclusionRule(BaseModel):
    companies: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    strictness: Strictness = "hard"


class DealBreakers(BaseModel):
    level: LevelRule = Field(default_factory=LevelRule)
    job_types: JobTypeRule = Field(default_factory=JobTypeRule)
    location: LocationRule = Field(default_factory=LocationRule)
    sponsorship: SponsorshipRule = Field(default_factory=SponsorshipRule)
    exclusions: ExclusionRule = Field(default_factory=ExclusionRule)


class ScoreWeights(BaseModel):
    """Final score blend (see docs/PLAN.md). Must add up to 1."""

    ai: float = Field(0.5, ge=0, le=1)
    retrieval: float = Field(0.3, ge=0, le=1)
    freshness: float = Field(0.1, ge=0, le=1)
    taste: float = Field(0.1, ge=0, le=1)

    @model_validator(mode="after")
    def _sum_to_one(self) -> "ScoreWeights":
        if abs(self.ai + self.retrieval + self.freshness + self.taste - 1) > 0.001:
            raise ValueError("weights must add up to 1")
        return self


HHMM = r"^([01]\d|2[0-3]):[0-5]\d$"


class Notifications(BaseModel):
    """Web push preferences (the Notifier, app/agents/notifier.py)."""

    enabled: bool = True
    include_possible: bool = False  # also count new Possible matches, not just Strong
    quiet_hours: bool = True
    quiet_start: str = Field("22:00", pattern=HHMM)  # no pushes from...
    quiet_end: str = Field("07:00", pattern=HHMM)  # ...until (may wrap past midnight)
    timezone: str = "America/New_York"

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str) -> str:
        return _check_timezone(v)


class SettingsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    deal_breakers: DealBreakers
    mode: MatchMode
    weights: ScoreWeights
    notifications: Notifications
    use_learned_weights: bool = False
    user_edited: bool
    updated_at: datetime

    @field_validator("notifications", mode="before")
    @classmethod
    def _defaults(cls, v: Any) -> Any:
        return v or {}  # rows from before M8 hold {}


class SettingsUpdate(BaseModel):
    deal_breakers: DealBreakers | None = None
    mode: MatchMode | None = None
    weights: ScoreWeights | None = None
    notifications: Notifications | None = None
    use_learned_weights: bool | None = None


# ---------- Companies ----------


class CompanyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    ats: str
    ats_token: str
    careers_url: str | None
    tier: int
    discovered_via: str
    watch: bool
    enabled: bool
    last_polled_at: datetime | None
    last_job_seen_at: datetime | None
    consecutive_failures: int


class CompanyIn(BaseModel):
    """Add a company by pasting its job-board URL (any supported ATS, see app/ats.py)."""

    careers_url: str = Field(min_length=5, max_length=500)
    name: str | None = Field(default=None, max_length=255)
    watch: bool = True
    # Not a supported ATS: read the company's own careers page with the Career-Page Reader
    # (headless browser + LLM). Needs a name, and is always watched.
    custom_page: bool = False


class CompaniesSummary(BaseModel):
    total: int
    enabled: int
    by_ats: dict[str, int]
    by_tier: dict[str, int]  # enabled boards only
    by_discovered_via: dict[str, int]
    discovery_queue: dict[str, int]  # pending / verified / rejected / blocked


class CompanyUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    watch: bool | None = None
    enabled: bool | None = None
    tier: int | None = Field(default=None, ge=1, le=3)


# ---------- Jobs ----------


class JobSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    source: str
    external_id: str
    company_id: int | None
    company_name: str
    title: str
    location: str | None
    remote: bool | None
    employment_type: str | None
    salary_min: int | None
    salary_max: int | None
    salary_currency: str | None
    apply_url: str | None
    posted_at: datetime | None
    first_seen_at: datetime
    last_seen_at: datetime
    active: bool
    duplicate_of_id: int | None
    resolution: str | None = None  # LinkedIn jobs: pending | matched | linkedin_only
    resolved_job_id: int | None = None  # the ATS posting a LinkedIn job was matched to
    snippet_only: bool = False  # alert job: only a short snippet, scored provisionally


class JobDetail(JobSummary):
    description: str
    ats_type: str | None
    dedupe_hash: str


class JobPage(BaseModel):
    items: list[JobSummary]
    total: int
    page: int
    page_size: int


# ---------- LinkedIn link submit ----------


class LinkedInIn(BaseModel):
    """A LinkedIn job link plus the job text copied from the page. The link is never fetched."""

    url: str = Field(min_length=10, max_length=2000)
    text: str = Field(min_length=50, max_length=50_000)


class LinkedInOut(BaseModel):
    job: JobDetail
    requirements: list[str]


# ---------- Matching feed, feedback, job status ----------

FeedLabel = Literal["strong", "possible", "low", "hidden"]
FeedFlag = Literal["stretch", "ai_pick", "explore"]
Thumb = Literal["up", "down"]
FeedbackReason = Literal["too_senior", "not_interested_field", "company", "location", "other"]
JobStatusValue = Literal["saved", "applied", "hidden"]


class MatchOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    final_score: float | None
    label: str | None
    flags: list[str]
    filter_reason: str | None
    retrieval_score: float | None
    rerank_score: float | None
    taste_score: float | None
    llm_result: dict[str, Any] | None  # MatchJudgement: score, reasons, skills...
    explore_role: str | None


class FeedbackIn(BaseModel):
    job_id: int
    thumb: Thumb
    reason: FeedbackReason | None = Field(None, description="Why not (thumbs down only)")

    @model_validator(mode="after")
    def _reason_for_downs(self) -> "FeedbackIn":
        if self.thumb == "up":
            self.reason = None
        elif self.reason is None:
            self.reason = "other"
        return self


class FeedbackOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    job_id: int
    thumb: str
    reason: str | None
    created_at: datetime


class JobStatusIn(BaseModel):
    status: JobStatusValue
    notes: str | None = Field(None, max_length=5000)


class JobStatusOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    job_id: int
    status: str
    notes: str | None
    updated_at: datetime


class FeedItem(BaseModel):
    job: JobSummary
    match: MatchOut
    feedback: FeedbackOut | None
    status: JobStatusOut | None


class FeedPage(BaseModel):
    items: list[FeedItem]
    total: int
    page: int
    page_size: int


class SuggestedRole(BaseModel):
    role: str
    liked_ai_picks: int


# ---------- Learned weights and Insights (M9) ----------


class Explanation(BaseModel):
    feature: str
    coefficient: float  # standardised: the change in log-odds of 👍 per standard deviation
    direction: Literal["up", "down"]
    text: str


class RankingModelOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    trained_at: datetime
    n_ratings: int
    n_train: int
    n_val: int
    features: list[str]
    coefficients: list[float]
    metrics: dict[str, Any]
    accepted: bool
    reason: str


class LearningOut(BaseModel):
    use_learned_weights: bool
    active: Literal["hand", "learned"]
    hand_weights: ScoreWeights
    learned_weights: ScoreWeights | None
    active_weights: ScoreWeights
    model: RankingModelOut | None
    explanation: list[Explanation]
    ratings: int  # 👍/👎 given so far
    min_ratings: int  # needed before the first training
    new_since_model: int
    retrain_after: int  # new ratings that trigger the nightly retrain


class RetrainOut(BaseModel):
    status: str  # trained | not_enough | one_class
    reason: str
    learning: LearningOut


class EvalRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    created_at: datetime
    source: str
    n_labels: int
    n_relevant: int
    k: int
    metrics: dict[str, dict[str, float]]


class InsightRun(BaseModel):
    id: int
    status: str
    trigger: str
    started_at: datetime | None
    duration_s: float | None
    funnel: dict[str, Any]
    registry_total: int | None
    registry_by_tier: dict[str, int]


class SpendOut(BaseModel):
    month_usd: float
    cap_usd: float
    calls: int
    failed_calls: int


class RegistryOut(BaseModel):
    total: int
    enabled: int
    by_tier: dict[str, int]
    by_ats: dict[str, int]
    by_discovered_via: dict[str, int]


class InsightsOut(BaseModel):
    runs: list[InsightRun]  # oldest first
    eval: EvalRunOut | None
    learning: LearningOut
    spend: SpendOut
    registry: RegistryOut
