"""Orchestrator: one run = one task per due board and per due feed, then the Matcher.

Flow (each step is a Celery task, see app/worker.py):
1. `start_run` marks the run running and plans the work: every enabled board that is due
   by its tier (app/agents/tiers.py) and, for "all" runs, every configured feed not yet
   collected today. Each gets an `agent_runs` row (status "queued"); the worker queues
   `collect_company` / `collect_feed` for each.
2. `collect_company` polls one board, saves the postings with the Organizer and records
   the outcome on its agent_run. `collect_feed` does the same for a feed and sends its
   apply links to Discovery. Any error is caught and recorded there, so one broken board
   never fails the run.
3. Whichever task finishes last calls `finish_run_if_done`, which sums the agent_runs into
   the run's stats and queues the Matcher (`match_run`), which embeds new jobs, scores
   them, recomputes tiers and marks the run succeeded. "Last one out" is decided by an
   atomic UPDATE ... WHERE status = 'running': only one task can win it, so stats are
   written once.

This needs no Celery result backend (a chord would), just the database we already have.
"""

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.agents import career_pages, discovery, linkedin_alerts
from app.agents.feeds import FEEDS, configured_feeds, search_context
from app.agents.organizer import known_ids, organize_board, organize_feed
from app.agents.sources import COLLECTORS
from app.agents.tiers import is_due
from app.config import get_settings
from app.db import SessionLocal, ensure_utc, utcnow
from app.http import polite_fetch
from app.models import AgentRun, Company, Run

log = logging.getLogger(__name__)

MAX_CONSECUTIVE_FAILURES = 5  # then the board is disabled until re-enabled in the app
PENDING = ("queued", "running")
FEED_INTERVAL = timedelta(hours=20)  # feeds are daily (a bit under a day, like tier 2)


@dataclass
class Plan:
    """What a run will do: [(agent_run_id, company_id)] and [(agent_run_id, feed name)]."""

    boards: list[tuple[int, int]] = field(default_factory=list)
    feeds: list[tuple[int, str]] = field(default_factory=list)
    pages: list[tuple[int, int]] = field(default_factory=list)  # (agent_run_id, company_id)
    alerts: int | None = None  # agent_run_id of the LinkedIn Alert Reader, if it runs

    def empty(self) -> bool:
        return not (self.boards or self.feeds or self.pages or self.alerts)


def feed_is_due(db: Session, name: str, now: datetime) -> bool:
    last = db.scalar(
        select(func.max(AgentRun.created_at)).where(
            AgentRun.agent == f"feed.{name}", AgentRun.status == "succeeded"
        )
    )
    return last is None or now - ensure_utc(last) >= FEED_INTERVAL


def start_run(run_id: int) -> Plan:
    """Mark the run running and plan its work: boards due by tier, then due feeds."""
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        if run is None or run.status != "queued":
            return Plan()
        now = utcnow()
        run.status = "running"
        run.started_at = now
        query = select(Company).where(Company.enabled, Company.ats.in_(COLLECTORS))
        if run.scope == "watched":
            query = query.where(Company.watch)
        boards: list[tuple[AgentRun, int]] = []
        not_due = 0
        for company in db.scalars(query.order_by(Company.tier, Company.id)):
            if not is_due(company, now):
                not_due += 1
                continue
            agent_run = AgentRun(
                run_id=run_id,
                agent=f"collector.{company.ats}",
                target=company.ats_token,
                status="queued",
            )
            db.add(agent_run)
            boards.append((agent_run, company.id))
        feeds: list[tuple[AgentRun, str]] = []
        if run.scope == "all":
            for feed in configured_feeds():
                if feed_is_due(db, feed.name, now):
                    agent_run = AgentRun(
                        run_id=run_id, agent=f"feed.{feed.name}", target=feed.name, status="queued"
                    )
                    db.add(agent_run)
                    feeds.append((agent_run, feed.name))
        # Career pages: custom (non-ATS) companies I watch, due by tier like boards.
        pages: list[tuple[AgentRun, int]] = []
        custom = select(Company).where(
            Company.enabled,
            Company.watch,
            Company.ats == "custom",
            Company.careers_url.is_not(None),
        )
        for company in db.scalars(custom.order_by(Company.id)):
            if is_due(company, now):
                agent_run = AgentRun(
                    run_id=run_id, agent="career_page", target=company.name, status="queued"
                )
                db.add(agent_run)
                pages.append((agent_run, company.id))
        alerts = None
        if run.scope == "all" and get_settings().imap_configured():
            alerts = AgentRun(
                run_id=run_id, agent="linkedin_alerts", target="imap", status="queued"
            )
            db.add(alerts)
        run.stats = {"companies_not_due": not_due}
        db.commit()
        plan = Plan(
            boards=[(a.id, company_id) for a, company_id in boards],
            feeds=[(a.id, name) for a, name in feeds],
            pages=[(a.id, company_id) for a, company_id in pages],
            alerts=alerts.id if alerts else None,
        )
    if plan.empty():
        finish_run_if_done(run_id)
    return plan


def collect_company(agent_run_id: int, company_id: int) -> None:
    """Collector + Organizer for one company board."""
    started = time.perf_counter()
    with SessionLocal() as db:
        agent_run = db.get(AgentRun, agent_run_id)
        company = db.get(Company, company_id)
        if agent_run is None or company is None or agent_run.status not in PENDING:
            return
        agent_run.status = "running"
        db.commit()
        now = utcnow()
        try:
            collector = COLLECTORS[company.ats]
            postings = collector(
                polite_fetch.get_client(),
                company.ats_token,
                company.name,
                known=known_ids(db, company),
            )
            result = organize_board(db, company, postings, now)
            company.consecutive_failures = 0
            agent_run.status = "succeeded"
            agent_run.items_in = len(postings)
            agent_run.items_out = result.new + result.updated
            agent_run.stats = result.as_dict()
        except Exception as exc:  # recorded on the agent_run; the run carries on
            db.rollback()
            log.warning("collector %s:%s failed: %r", company.ats, company.ats_token, exc)
            company.consecutive_failures += 1
            if company.consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                company.enabled = False
            agent_run.status = "failed"
            agent_run.error = f"{type(exc).__name__}: {exc}"[:2000]
        company.last_polled_at = now
        agent_run.duration_ms = int((time.perf_counter() - started) * 1000)
        run_id = agent_run.run_id
        db.commit()
    finish_run_if_done(run_id)


def collect_feed(agent_run_id: int, name: str) -> None:
    """One feed (aggregator API or GitHub list) + Organizer + Discovery of its links."""
    started = time.perf_counter()
    with SessionLocal() as db:
        agent_run = db.get(AgentRun, agent_run_id)
        if agent_run is None or agent_run.status not in PENDING:
            return
        agent_run.status = "running"
        db.commit()
        feed = FEEDS[name]
        now = utcnow()
        try:
            postings = feed.collect(polite_fetch.get_client(), search_context(db))
            result = organize_feed(db, feed.name, postings, now, complete=feed.complete)
            hints = {p.apply_url: p.company_name for p in postings if p.apply_url}
            found = discovery.record_urls(db, hints.keys(), feed.via, hints)
            agent_run.status = "succeeded"
            agent_run.items_in = len(postings)
            agent_run.items_out = result.new + result.updated
            agent_run.stats = {**result.as_dict(), "boards_discovered": found}
        except polite_fetch.RobotsDisallowed as exc:
            # Not a broken feed: robots.txt says no, so we don't call it. Say so, quietly.
            db.rollback()
            agent_run.status = "succeeded"
            agent_run.items_in = agent_run.items_out = 0
            agent_run.stats = {"skipped": f"robots.txt disallows {exc}"[:500]}
        except Exception as exc:
            db.rollback()
            log.warning("feed %s failed: %r", name, exc)
            agent_run.status = "failed"
            agent_run.error = f"{type(exc).__name__}: {exc}"[:2000]
        agent_run.duration_ms = int((time.perf_counter() - started) * 1000)
        run_id = agent_run.run_id
        db.commit()
    finish_run_if_done(run_id)


def _begin(db: Session, agent_run_id: int) -> AgentRun | None:
    agent_run = db.get(AgentRun, agent_run_id)
    if agent_run is None or agent_run.status not in PENDING:
        return None
    agent_run.status = "running"
    db.commit()
    return agent_run


def collect_career_page(agent_run_id: int, company_id: int) -> None:
    """Career-Page Reader for one custom company (headless browser + LLM on change)."""
    started = time.perf_counter()
    with SessionLocal() as db:
        company = db.get(Company, company_id)
        agent_run = _begin(db, agent_run_id) if company else None
        if agent_run is None or company is None:
            return
        now = utcnow()
        try:
            with career_pages.open_browser() as browser:
                result = career_pages.read_company(
                    db, company, browser, polite_fetch.get_client(), now
                )
            company.consecutive_failures = 0
            agent_run.status = "succeeded"
            agent_run.items_in = result.jobs_found
            agent_run.items_out = result.new + result.updated
            agent_run.stats = result.as_dict()
        except polite_fetch.RobotsDisallowed as exc:
            db.rollback()
            agent_run.status = "succeeded"
            agent_run.items_in = agent_run.items_out = 0
            agent_run.stats = {"skipped": f"robots.txt disallows {exc}"[:500]}
        except Exception as exc:
            db.rollback()
            log.warning("career page %s failed: %r", company.careers_url, exc)
            company.consecutive_failures += 1
            if company.consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                company.enabled = False
            agent_run.status = "failed"
            agent_run.error = f"{type(exc).__name__}: {exc}"[:2000]
        company.last_polled_at = now
        agent_run.duration_ms = int((time.perf_counter() - started) * 1000)
        run_id = agent_run.run_id
        db.commit()
    finish_run_if_done(run_id)


def collect_alerts(agent_run_id: int) -> None:
    """LinkedIn Alert Reader: the second Gmail inbox over IMAP."""
    started = time.perf_counter()
    with SessionLocal() as db:
        agent_run = _begin(db, agent_run_id)
        if agent_run is None:
            return
        try:
            mailbox = linkedin_alerts.open_mailbox()
            try:
                result = linkedin_alerts.read_alerts(
                    db, mailbox, utcnow(), get_settings().imap_max_messages
                )
            finally:
                mailbox.close()
            agent_run.status = "succeeded"
            agent_run.items_in = result.cards
            agent_run.items_out = result.new
            agent_run.stats = result.as_dict()
        except Exception as exc:  # wrong password, Gmail down...: recorded, run carries on
            db.rollback()
            log.warning("LinkedIn alert reader failed: %r", exc)
            agent_run.status = "failed"
            agent_run.error = f"{type(exc).__name__}: {exc}"[:2000]
        agent_run.duration_ms = int((time.perf_counter() - started) * 1000)
        run_id = agent_run.run_id
        db.commit()
    finish_run_if_done(run_id)


def finish_run_if_done(run_id: int) -> None:
    with SessionLocal() as db:
        pending = db.scalar(
            select(func.count())
            .select_from(AgentRun)
            .where(AgentRun.run_id == run_id, AgentRun.status.in_(PENDING))
        )
        if pending:
            return
        claimed = db.execute(
            update(Run).where(Run.id == run_id, Run.status == "running").values(status="finalizing")
        ).rowcount
        db.commit()
        if not claimed:  # another task already finished this run
            return

        run = db.get(Run, run_id)
        agent_runs = db.scalars(select(AgentRun).where(AgentRun.run_id == run_id)).all()
        failures = [a for a in agent_runs if a.status == "failed"]
        stats = {
            "companies_polled": sum(a.agent.startswith("collector.") for a in agent_runs),
            "companies_not_due": (run.stats or {}).get("companies_not_due", 0),
            "feeds_polled": sum(a.agent.startswith("feed.") for a in agent_runs),
            "career_pages_read": sum(a.agent == "career_page" for a in agent_runs),
            "jobs_fetched": sum(a.items_in or 0 for a in agent_runs),
            "new": 0,
            "updated": 0,
            "deactivated": 0,
            "boards_discovered": 0,
            "failures": len(failures),
        }
        for a in agent_runs:
            for key in ("new", "updated", "deactivated", "boards_discovered"):
                stats[key] += (a.stats or {}).get(key, 0)
        run.stats = stats
        if agent_runs and len(failures) == len(agent_runs):
            run.status = "failed"
            run.error = "every collector failed; first error: " + (failures[0].error or "")
            run.finished_at = utcnow()
            db.commit()
            return
        run.status = "matching"  # the Matcher finishes the run (app/agents/matcher/)
        db.commit()

    from app.worker import match_run  # lazy: the worker module imports this one

    match_run.delay(run_id)
