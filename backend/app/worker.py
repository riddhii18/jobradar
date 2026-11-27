"""Celery app: the task queue that runs every agent.

Processes (see docker-compose.yml):
  worker: celery -A app.worker worker   -> executes tasks from Redis
  beat:   celery -A app.worker beat     -> the clock; queues `tick` every minute

Schedules live in the database (editable in the app), so Beat only runs one fixed
`tick` task. `tick` checks which schedules are due and queues a run for each.
That way schedule edits apply on the next minute, with no restart.

A run: orchestrate -> one task per due board, feed, career page and the LinkedIn alert
inbox -> match_run (resolver, embedder, matcher) -> tiers -> notifier (web push).

Beat also runs two fixed housekeeping tasks (M7):
  verify_discoveries   hourly: check a batch of newly spotted job boards (app/agents/discovery.py)
  discover_commoncrawl monthly (3rd, 04:00 UTC): seed boards from Common Crawl
and one for M9:
  learn_nightly        daily 05:30 UTC: retrain the learned weights (once 10+ new ratings)
                       and re-run the feedback eval (app/agents/learning.py, app/evaluation.py)
"""

import logging

from celery import Celery
from celery.schedules import crontab
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal, ensure_utc, utcnow
from app.models import Run, Schedule
from app.scheduling import is_due

log = logging.getLogger(__name__)
settings = get_settings()

celery_app = Celery("jobradar", broker=settings.redis_url)
celery_app.conf.update(
    task_always_eager=settings.celery_always_eager,
    task_acks_late=True,  # if a worker crashes mid-task, the task is redelivered
    worker_prefetch_multiplier=1,
    timezone="UTC",
    beat_schedule={
        "tick-every-minute": {"task": "app.worker.tick", "schedule": 60.0},
        "verify-discoveries-hourly": {
            "task": "app.worker.verify_discoveries",
            "schedule": crontab(minute=17),
        },
        "commoncrawl-monthly": {
            "task": "app.worker.discover_commoncrawl",
            "schedule": crontab(minute=0, hour=4, day_of_month=3),
        },
        "learn-nightly": {
            "task": "app.worker.learn_nightly",
            "schedule": crontab(minute=30, hour=5),
        },
    },
)

ACTIVE = ("queued", "running", "finalizing", "matching")


@celery_app.task(name="app.worker.tick")
def tick() -> list[int]:
    """Queue a run for every enabled schedule that is due. Returns the new run ids."""
    started: list[int] = []
    now = utcnow()
    with SessionLocal() as db:
        for schedule in db.scalars(select(Schedule).where(Schedule.enabled)):
            last = ensure_utc(schedule.last_run_at or schedule.created_at)
            if not is_due(schedule.cron, schedule.timezone, last, now):
                continue
            schedule.last_run_at = now
            # Overlap protection: skip if this schedule's previous run hasn't finished.
            busy = db.scalar(
                select(Run.id).where(Run.schedule_id == schedule.id, Run.status.in_(ACTIVE))
            )
            if busy:
                log.info("schedule %s due but run %s still active; skipping", schedule.id, busy)
                continue
            run = Run(
                schedule_id=schedule.id,
                trigger="schedule",
                scope=schedule.scope,
                status="queued",
                stats={},
            )
            db.add(run)
            db.flush()
            started.append(run.id)
        db.commit()
    for run_id in started:
        enqueue_run(run_id)
    return started


@celery_app.task(name="app.worker.orchestrate")
def orchestrate(run_id: int) -> None:
    """Start a run: queue one collector task per enabled company (app/agents/orchestrator.py).

    Whichever collector task completes last queues `match_run`, which finishes the run.
    """
    from app.agents import orchestrator

    try:
        plan = orchestrator.start_run(run_id)
    except Exception as exc:  # e.g. the database is unreachable: record it on the run
        with SessionLocal() as db:
            run = db.get(Run, run_id)
            if run is not None:
                run.status = "failed"
                run.error = repr(exc)
                run.finished_at = utcnow()
                db.commit()
        raise
    for agent_run_id, company_id in plan.boards:
        collect_company.delay(agent_run_id, company_id)
    for agent_run_id, name in plan.feeds:
        collect_feed.delay(agent_run_id, name)
    for agent_run_id, company_id in plan.pages:
        collect_career_page.delay(agent_run_id, company_id)
    if plan.alerts is not None:
        collect_alerts.delay(plan.alerts)


@celery_app.task(name="app.worker.collect_company")
def collect_company(agent_run_id: int, company_id: int) -> None:
    """Job-board collector + Organizer for one company."""
    from app.agents import orchestrator

    orchestrator.collect_company(agent_run_id, company_id)


@celery_app.task(name="app.worker.collect_feed")
def collect_feed(agent_run_id: int, name: str) -> None:
    """Job API / GitHub list feed + Organizer + Discovery of its links."""
    from app.agents import orchestrator

    orchestrator.collect_feed(agent_run_id, name)


@celery_app.task(name="app.worker.collect_career_page")
def collect_career_page(agent_run_id: int, company_id: int) -> None:
    """Career-Page Reader for one custom careers page (headless Chromium)."""
    from app.agents import orchestrator

    orchestrator.collect_career_page(agent_run_id, company_id)


@celery_app.task(name="app.worker.collect_alerts")
def collect_alerts(agent_run_id: int) -> None:
    """LinkedIn Alert Reader (IMAP)."""
    from app.agents import orchestrator

    orchestrator.collect_alerts(agent_run_id)


@celery_app.task(name="app.worker.verify_discoveries")
def verify_discoveries(limit: int | None = None) -> dict[str, int]:
    """Check a batch of pending job boards, one API call each (app/agents/discovery.py)."""
    from app.agents import discovery
    from app.http import polite_fetch

    with SessionLocal() as db:
        stats = discovery.verify_pending(
            db, polite_fetch.get_client(), limit or settings.discovery_verify_batch
        )
    return stats.as_dict()


@celery_app.task(name="app.worker.discover_commoncrawl")
def discover_commoncrawl(ats: list[str] | None = None, limit: int | None = None) -> dict:
    """Common Crawl seed agent (app/agents/commoncrawl.py), then verify a first batch."""
    from app.agents import commoncrawl

    with SessionLocal() as db:
        stats = commoncrawl.seed(
            db,
            commoncrawl.make_client(),
            ats or list(commoncrawl.CDX_PATTERNS),
            limit or settings.commoncrawl_max_new,
        )
    verify_discoveries.delay()
    return stats.as_dict()


def enqueue_run(run_id: int) -> None:
    orchestrate.delay(run_id)


@celery_app.task(name="app.worker.parse_resume")
def parse_resume(resume_id: int) -> None:
    """Resume Reader agent (see app/agents/resume_reader.py)."""
    from app.agents import resume_reader  # lazy: keeps pypdf/mammoth/torch out of Beat

    resume_reader.run(resume_id)


@celery_app.task(name="app.worker.match_run")
def match_run(run_id: int) -> None:
    """Job Embedder + Matcher after collection (app/agents/matcher/pipeline.py)."""
    from app.agents import tiers
    from app.agents.matcher import pipeline  # lazy: keeps torch out of Beat

    pipeline.match_run(run_id)
    with SessionLocal() as db:  # fresh matches and jobs: move boards between tiers
        tiers.recompute_tiers(db, utcnow())
        run = db.get(Run, run_id)
        if run is not None:  # registry size over time, for the Insights page
            run.stats = {**(run.stats or {}), "registry": tiers.registry_counts(db)}
            db.commit()
        if run is not None and run.status == "succeeded":
            notify(db, run_id)


def notify(db, run_id: int) -> None:
    """Notifier agent: one push for the run's new strong matches. Never fails the run."""
    from app.agents import notifier
    from app.agents.matcher.pipeline import Stage

    stage = Stage(db, run_id, "notifier", "push")
    try:
        result = notifier.notify_all(db, utcnow())
        stage.done(result.strong + result.possible, result.sent, **result.as_dict())
    except Exception as exc:
        log.warning("notifier failed for run %s: %r", run_id, exc)
        db.rollback()
        if stage.row is not None:
            stage.row.status = "failed"
            stage.row.error = f"{type(exc).__name__}: {exc}"[:2000]
            db.commit()


@celery_app.task(name="app.worker.refilter_matches")
def refilter_matches(user_id: int) -> None:
    """Settings changed: re-check deal-breakers and scores (no models, no LLM)."""
    from app.agents.matcher import pipeline

    with SessionLocal() as db:
        pipeline.refilter(db, user_id)


def learn(db, user_id: int, force: bool = False) -> dict:
    """Retrain the learned weights if due (or forced), re-score when the active weights
    changed, and refresh the feedback eval. Returns what happened."""
    from app.agents import learning
    from app.agents.matcher import pipeline
    from app.evaluation import labels_from_feedback, run_eval
    from app.preferences import get_or_create

    if not force and not learning.retrain_due(db, user_id):
        return {"status": "skipped", "reason": "fewer new ratings than the retrain threshold"}
    row = get_or_create(db, user_id)
    before, _ = learning.active_weights(db, row)
    result = learning.train(db, user_id)
    after, _ = learning.active_weights(db, row)
    if after != before:
        pipeline.rescore(db, user_id)
    run_eval(db, labels_from_feedback(db), "feedback")
    return {"status": result.status, "reason": result.reason, "n_ratings": result.n_ratings}


@celery_app.task(name="app.worker.learn_nightly")
def learn_nightly() -> dict[int, dict]:
    """Nightly: learned weights + feedback eval for every user with settings."""
    from app.models import UserSettings

    with SessionLocal() as db:
        users = list(db.scalars(select(UserSettings.user_id)))
        return {user_id: learn(db, user_id) for user_id in users}
