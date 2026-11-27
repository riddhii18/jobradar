"""Database tables. Import every model here so Alembic and tests see them."""

from app.models.base import Base
from app.models.discovery import DiscoveryCandidate
from app.models.job import Company, Job
from app.models.learning import EvalRun, RankingModel
from app.models.llm_call import LLMCall
from app.models.match import Feedback, JobStatus, JudgeCache, LinkedInHelper, Match
from app.models.push import PushSubscription
from app.models.resume import Resume
from app.models.run import AgentRun, Run
from app.models.schedule import Schedule
from app.models.settings import UserSettings
from app.models.user import User, UserSession

__all__ = [
    "AgentRun",
    "Base",
    "Company",
    "DiscoveryCandidate",
    "EvalRun",
    "Feedback",
    "Job",
    "JobStatus",
    "JudgeCache",
    "LLMCall",
    "LinkedInHelper",
    "Match",
    "PushSubscription",
    "RankingModel",
    "Resume",
    "Run",
    "Schedule",
    "User",
    "UserSession",
    "UserSettings",
]
