"""Insights (M9): learned weights, the latest matching eval, funnel and duration trends,
LLM spend and registry size, for the Insights page and Settings."""

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from app.agents import learning, tiers
from app.api.deps import DB, CurrentUser
from app.config import get_settings
from app.db import ensure_utc, utcnow
from app.llm.adapter import month_spend_usd, month_start
from app.models import EvalRun, Feedback, LLMCall, Run
from app.preferences import get_or_create
from app.schemas import (
    EvalRunOut,
    InsightRun,
    InsightsOut,
    LearningOut,
    RankingModelOut,
    RegistryOut,
    RetrainOut,
    ScoreWeights,
    SpendOut,
)

router = APIRouter(prefix="/api", tags=["insights"])


def learning_view(db: DB, user_id: int) -> LearningOut:
    row = get_or_create(db, user_id)
    model = learning.latest(db, user_id)
    active, source = learning.active_weights(db, row)
    cfg = get_settings()
    return LearningOut(
        use_learned_weights=row.use_learned_weights,
        active=source,  # type: ignore[arg-type]
        hand_weights=ScoreWeights.model_validate(row.weights),
        learned_weights=model.learned_weights if model and model.learned_weights else None,
        active_weights=active,
        model=RankingModelOut.model_validate(model) if model else None,
        explanation=learning.explain(model) if model else [],
        ratings=db.scalar(select(func.count(Feedback.id))) or 0,
        min_ratings=cfg.learn_min_ratings,
        new_since_model=learning.new_ratings_since(db, model) if model else 0,
        retrain_after=cfg.learn_retrain_new_ratings,
    )


@router.get("/learning", response_model=LearningOut)
def get_learning(db: DB, user: CurrentUser):
    """Hand-set vs learned weights, and what the model says matters to me."""
    out = learning_view(db, user.id)
    db.commit()
    return out


@router.post("/learning/retrain", response_model=RetrainOut)
def retrain(db: DB, user: CurrentUser):
    """ "Retrain now": fit on all ratings (a second or less), re-score if the weights
    changed, and refresh the feedback eval."""
    from app.worker import learn

    result = learn(db, user.id, force=True)
    return RetrainOut(
        status=result["status"], reason=result["reason"], learning=learning_view(db, user.id)
    )


def _run_out(run: Run) -> InsightRun:
    stats = run.stats or {}
    registry = stats.get("registry") or {}
    duration = None
    if run.finished_at is not None:
        start = ensure_utc(run.started_at or run.created_at)
        duration = round((ensure_utc(run.finished_at) - start).total_seconds(), 1)
    return InsightRun(
        id=run.id,
        status=run.status,
        trigger=run.trigger,
        started_at=run.started_at or run.created_at,
        duration_s=duration,
        funnel=stats.get("funnel") or {},
        registry_total=registry.get("enabled"),
        registry_by_tier=registry.get("by_tier") or {},
    )


@router.get("/insights", response_model=InsightsOut)
def insights(db: DB, user: CurrentUser, runs: int = Query(default=20, ge=1, le=100)):
    recent = db.scalars(select(Run).order_by(Run.id.desc()).limit(runs)).all()
    latest_eval = db.scalar(select(EvalRun).order_by(EvalRun.id.desc()).limit(1))
    since = month_start(utcnow())
    calls = db.execute(
        select(LLMCall.success, func.count(LLMCall.id))
        .where(LLMCall.created_at >= since)
        .group_by(LLMCall.success)
    ).all()
    by_success = {bool(ok): n for ok, n in calls}
    out = InsightsOut(
        runs=[_run_out(r) for r in reversed(recent)],
        eval=EvalRunOut.model_validate(latest_eval) if latest_eval else None,
        learning=learning_view(db, user.id),
        spend=SpendOut(
            month_usd=round(month_spend_usd(db), 4),
            cap_usd=get_settings().llm_monthly_budget_usd,
            calls=sum(by_success.values()),
            failed_calls=by_success.get(False, 0),
        ),
        registry=RegistryOut(**tiers.registry_counts(db)),
    )
    db.commit()
    return out
