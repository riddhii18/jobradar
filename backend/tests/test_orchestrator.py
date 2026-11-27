"""The full run in Celery eager mode: one collector task per company, against fixtures."""

import httpx
import pytest
from sqlalchemy import select

from app.agents import orchestrator
from app.db import SessionLocal
from app.http import polite_fetch
from app.models import AgentRun, Company, Job, Run
from tests.fakes import Router, board_routes, make_client


def add_company(name: str, ats: str, token: str, **kw) -> int:
    with SessionLocal() as db:
        company = Company(
            name=name, ats=ats, ats_token=token, tier=2, discovered_via="seed",
            watch=kw.get("watch", False), enabled=kw.get("enabled", True),
            consecutive_failures=kw.get("failures", 0),
        )  # fmt: skip
        db.add(company)
        db.commit()
        return company.id


@pytest.fixture
def router(monkeypatch) -> Router:
    routes = board_routes()
    routes["boards-api.greenhouse.io/v1/boards/broken/jobs"] = httpx.Response(500)
    router = Router(routes)
    client = make_client(router, min_interval=0, max_retries=0)
    monkeypatch.setattr(polite_fetch, "get_client", lambda: client)
    return router


def run_now(auth_client, scope: str = "all") -> dict:
    r = auth_client.post("/api/runs", json={"scope": scope})
    assert r.status_code == 202
    return auth_client.get("/api/runs").json()[0]  # eager mode: already finished


def test_run_polls_every_enabled_company_and_survives_a_failure(auth_client, router):
    add_company("Figma", "greenhouse", "figma")
    add_company("Palantir", "lever", "palantir")
    broken = add_company("Broken", "greenhouse", "broken")
    add_company("Disabled", "greenhouse", "disabled", enabled=False)

    run = run_now(auth_client)

    assert run["status"] == "succeeded", run["error"]
    funnel = run["stats"].pop("funnel")
    assert funnel == {"embedded": 6, "skipped": "no parsed resume yet"}
    registry = run["stats"].pop("registry")  # registry size after the run (M9 Insights)
    assert registry["enabled"] == 3 and registry["total"] == 4
    assert registry["by_ats"] == {"greenhouse": 2, "lever": 1}
    assert run["stats"] == {
        "companies_polled": 3,
        "companies_not_due": 0,
        "feeds_polled": 0,
        "career_pages_read": 0,
        "jobs_fetched": 6,
        "new": 6,
        "updated": 0,
        "deactivated": 0,
        "boards_discovered": 0,
        "failures": 1,
    }
    with SessionLocal() as db:
        agent_runs = db.scalars(select(AgentRun).where(AgentRun.run_id == run["id"])).all()
        by_target = {a.target: a for a in agent_runs}
        assert by_target["figma"].status == "succeeded" and by_target["figma"].items_in == 3
        assert by_target["broken"].status == "failed" and "500" in by_target["broken"].error
        assert all(a.duration_ms is not None for a in agent_runs)
        assert db.get(Company, broken).consecutive_failures == 1
        assert db.query(Job).filter_by(active=True).count() == 6
    assert not any("disabled" in p for p in router.paths())

    second = run_now(auth_client)  # same boards again: nothing new
    assert (second["stats"]["new"], second["stats"]["updated"]) == (0, 0)


def test_watched_scope_polls_only_watched(auth_client, router):
    add_company("Figma", "greenhouse", "figma", watch=True)
    add_company("Palantir", "lever", "palantir")
    run = run_now(auth_client, scope="watched")
    assert run["stats"]["companies_polled"] == 1


def test_run_fails_only_if_every_company_fails(auth_client, router):
    add_company("Broken", "greenhouse", "broken")
    run = run_now(auth_client)
    assert run["status"] == "failed"
    assert "every collector failed" in run["error"]


def test_board_is_disabled_after_repeated_failures(auth_client, router):
    cid = add_company(
        "Broken", "greenhouse", "broken", failures=orchestrator.MAX_CONSECUTIVE_FAILURES - 1
    )
    run_now(auth_client)
    with SessionLocal() as db:
        assert db.get(Company, cid).enabled is False


def test_finish_is_idempotent(auth_client, router):
    add_company("Figma", "greenhouse", "figma")
    run = run_now(auth_client)
    orchestrator.finish_run_if_done(run["id"])  # a late duplicate call changes nothing
    with SessionLocal() as db:
        assert db.get(Run, run["id"]).stats == run["stats"]
