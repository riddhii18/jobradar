"""Tiered polling, and the feeds (GitHub lists, Adzuna, Jooble, USAJobs) in a run."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.agents import tiers
from app.agents.feeds import Search, adzuna, github_newgrad, jooble, usajobs
from app.config import get_settings
from app.db import SessionLocal
from app.http import polite_fetch
from app.models import AgentRun, Company, DiscoveryCandidate, Job, Match, Resume
from tests.fakes import FIXTURES, Router, board_routes, fixture, make_client

NOW = datetime(2026, 11, 26, 12, tzinfo=UTC)
SIMPLIFY = "raw.githubusercontent.com/SimplifyJobs/New-Grad-Positions/dev/README.md"
SPEEDY = "raw.githubusercontent.com/speedyapply/2026-SWE-College-Jobs/main/NEW_GRAD_USA.md"


def company(name: str, **kw) -> int:
    with SessionLocal() as db:
        row = Company(
            name=name,
            ats=kw.get("ats", "greenhouse"),
            ats_token=kw.get("token", name.lower()),
            tier=kw.get("tier", 2),
            discovered_via="seed",
            watch=kw.get("watch", False),
            enabled=True,
            consecutive_failures=0,
            last_polled_at=kw.get("polled"),
            created_at=kw.get("created", NOW - timedelta(days=90)),
        )
        db.add(row)
        db.commit()
        return row.id


def job(company_id: int, ext: str, **kw) -> int:
    with SessionLocal() as db:
        row = Job(
            source="greenhouse",
            external_id=ext,
            dedupe_hash=ext,
            company_id=company_id,
            company_name="x",
            title="Engineer",
            description="",
            posted_at=kw.get("posted"),
            first_seen_at=kw.get("seen", NOW - timedelta(days=90)),
            last_seen_at=NOW,
            active=True,
            missed_polls=0,
        )
        db.add(row)
        db.commit()
        return row.id


# ---------- tiers ----------


def test_recompute_tiers():
    watched = company("Watched", watch=True)
    matched = company("Matched")
    busy = company("Busy")
    seen_later = company("SeenLater")
    first_poll_only = company("FirstPollOnly", created=NOW - timedelta(days=2))
    quiet = company("Quiet", tier=1)

    job_id = job(matched, "m1", posted=NOW - timedelta(days=200))
    job(busy, "b1", posted=NOW - timedelta(days=5))
    job(seen_later, "s1", seen=NOW - timedelta(days=3))  # no posted date, seen after 1st poll
    job(first_poll_only, "f1", seen=NOW - timedelta(days=2))  # seen on the first poll only
    job(quiet, "q1", posted=NOW - timedelta(days=60))
    with SessionLocal() as db:
        resume = Resume(
            user_id=1,
            version=1,
            filename="r.pdf",
            file_path="r.pdf",
            content_type="application/pdf",
            status="parsed",
            is_active=True,
        )
        db.add(resume)
        db.flush()
        db.add(
            Match(
                resume_id=resume.id,
                job_id=job_id,
                filter_result="pass",
                label="strong",
                updated_at=NOW - timedelta(days=3),
            )
        )
        db.commit()
        counts = tiers.recompute_tiers(db, NOW)
        got = {c.name: c.tier for c in db.scalars(select(Company))}
    assert got == {
        "Watched": 1,
        "Matched": 1,
        "Busy": 2,
        "SeenLater": 2,
        "FirstPollOnly": 3,
        "Quiet": 3,
    }
    assert counts == {1: 2, 2: 2, 3: 2}
    assert watched


@pytest.mark.parametrize(
    "tier,hours_ago,due",
    [(1, 0.1, True), (2, 10, False), (2, 21, True), (3, 24 * 5, False), (3, 24 * 7, True)],
)
def test_is_due(tier, hours_ago, due):
    row = Company(tier=tier, last_polled_at=NOW - timedelta(hours=hours_ago))
    assert tiers.is_due(row, NOW) is due
    assert tiers.is_due(Company(tier=3, last_polled_at=None), NOW)


@pytest.fixture
def boards(monkeypatch) -> Router:
    router = Router(board_routes())
    client = make_client(router, min_interval=0, max_retries=0)
    monkeypatch.setattr(polite_fetch, "get_client", lambda: client)
    return router


def test_run_polls_only_boards_that_are_due(auth_client, boards):
    recent = datetime.now(UTC) - timedelta(hours=2)
    company("Figma", token="figma", tier=2, polled=recent)  # polled 2 hours ago: not due
    company("Palantir", ats="lever", token="palantir", tier=3)  # never polled: due
    auth_client.post("/api/runs", json={"scope": "all"})
    run = auth_client.get("/api/runs").json()[0]
    assert run["status"] == "succeeded", run["error"]
    assert (run["stats"]["companies_polled"], run["stats"]["companies_not_due"]) == (1, 1)
    assert not any("greenhouse" in p for p in boards.paths())
    with SessionLocal() as db:  # tiers recomputed after the run: no recent postings = 3
        assert {c.name: c.tier for c in db.scalars(select(Company))}["Palantir"] in (2, 3)


# ---------- GitHub lists ----------


def test_parse_simplify_excerpt():
    text = (FIXTURES / "github_simplify_excerpt.md").read_text(encoding="utf-8")
    rows = github_newgrad.parse(text, "SimplifyJobs/New-Grad-Positions", NOW)
    titles = [r["title"] for r in rows]
    assert len(rows) == 9  # 8 open rows + 1 multi-location row; the 2 closed (🔒) are skipped
    assert rows[0]["company_name"] == "Scout AI"
    assert rows[0]["title"] == "Software Engineer New Grad - Core Systems"
    assert rows[0]["apply_url"] == (
        "https://jobs.ashbyhq.com/scout-ai/7da1991b-f264-4465-8747-8cc5421a9897/application?embed=true"
    )  # tracking parameters removed
    assert rows[0]["posted_at"] == NOW - timedelta(days=1)
    assert rows[2]["company_name"] == "WELLSTAR Technologies"  # the "↳" row
    assert "Boston, MA • Seattle, WA" in [r["location"] for r in rows]
    assert "locations" not in rows[-1]["location"] and " • " in rows[-1]["location"]
    assert "Software Engineer 1 - SQL Development" not in titles


def test_parse_speedyapply_markdown_table():
    text = (FIXTURES / "github_speedy_excerpt.md").read_text(encoding="utf-8")
    rows = github_newgrad.parse(text, "speedyapply/2026-SWE-College-Jobs", NOW)
    assert len(rows) == 6
    assert rows[0]["company_name"] == "NVIDIA" and rows[0]["location"] == "Santa Clara, CA"
    assert rows[0]["apply_url"].startswith("https://nvidia.wd5.myworkdayjobs.com/en-US/")
    assert rows[1]["apply_url"] == "https://www.amazon.jobs/jobs/10612860/apply"


@pytest.fixture
def github_on(monkeypatch):
    monkeypatch.setattr(get_settings(), "github_newgrad_enabled", True)


def feed_router() -> Router:
    return Router(
        {
            SIMPLIFY: httpx.Response(
                200, text=(FIXTURES / "github_simplify_excerpt.md").read_text(encoding="utf-8")
            ),
            SPEEDY: httpx.Response(
                200, text=(FIXTURES / "github_speedy_excerpt.md").read_text(encoding="utf-8")
            ),
        }
    )


def test_github_feed_runs_daily_and_feeds_discovery(auth_client, github_on, monkeypatch):
    router = feed_router()
    client = make_client(router, min_interval=0, max_retries=0)
    monkeypatch.setattr(polite_fetch, "get_client", lambda: client)

    auth_client.post("/api/runs", json={"scope": "all"})
    run = auth_client.get("/api/runs").json()[0]
    assert run["status"] == "succeeded", run["error"]
    assert run["stats"]["feeds_polled"] == 1 and run["stats"]["new"] == 15
    with SessionLocal() as db:
        jobs = db.scalars(select(Job).where(Job.source == "github_newgrad")).all()
        cands = {(c.ats, c.ats_token): c for c in db.scalars(select(DiscoveryCandidate))}
    assert len(jobs) == 15
    assert {j.ats_type for j in jobs} >= {"ashby", "lever", "workday", None}
    assert ("ashby", "scout-ai") in cands and (
        "workday",
        "nvidia.wd5/nvidiaexternalcareersite",
    ) in cands
    assert cands[("ashby", "scout-ai")].discovered_via == "github"
    assert cands[("ashby", "scout-ai")].name_hint == "Scout AI"
    assert run["stats"]["boards_discovered"] == len(cands)

    # A second run the same day doesn't fetch the lists again (daily feed).
    before = len(router.requests)
    auth_client.post("/api/runs", json={"scope": "all"})
    assert len(router.requests) == before


def test_complete_feed_deactivates_rows_gone_from_the_list(github_on):
    from app.agents.organizer import organize_feed

    text = (FIXTURES / "github_simplify_excerpt.md").read_text(encoding="utf-8")
    postings = github_newgrad.validate_all(github_newgrad.parse(text, "x", NOW), "github_newgrad")
    with SessionLocal() as db:
        organize_feed(db, "github_newgrad", postings, NOW, complete=True)
        for _ in range(2):  # the first row disappears (closed) for two polls
            result = organize_feed(db, "github_newgrad", postings[1:], NOW, complete=True)
        db.commit()
        gone = db.scalar(select(Job).where(Job.external_id == postings[0].external_id))
    assert result.deactivated == 1 and gone.active is False


# ---------- search APIs ----------

SEARCH = Search(queries=["python developer"], locations=["Austin, TX"])


@pytest.fixture
def keys(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "adzuna_app_id", "id")
    monkeypatch.setattr(s, "adzuna_app_key", SecretStr("key"))
    monkeypatch.setattr(s, "jooble_api_key", SecretStr("jkey"))
    monkeypatch.setattr(s, "usajobs_api_key", SecretStr("ukey"))
    monkeypatch.setattr(s, "usajobs_email", "me@example.com")


def test_search_feeds_skip_without_keys_or_queries():
    client = make_client(Router({}), min_interval=0)
    for feed in (adzuna, jooble, usajobs):
        assert feed.collect(client, SEARCH) == []  # no keys in the test settings


def test_adzuna(keys):
    router = Router(
        {
            "api.adzuna.com/v1/api/jobs/us/search/1": httpx.Response(
                200, json=fixture("adzuna_search.json")
            )
        }
    )
    postings = adzuna.collect(make_client(router, min_interval=0), SEARCH)
    first, second = postings
    assert (first.company_name, first.title, first.employment_type) == (
        "Widget Labs",
        "Junior Python Developer",
        "full_time",
    )
    assert (first.salary_min, first.salary_max) == (85000, 105000)
    assert second.salary_min is None  # Adzuna's predicted salary is not used
    params = router.requests[-1].url.params
    assert (params["what"], params["where"], params["app_id"]) == (
        "python developer",
        "Austin, TX",
        "id",
    )


def test_jooble(keys):
    router = Router(
        {"jooble.org/api/jkey": httpx.Response(200, json=fixture("jooble_search.json"))}
    )
    first, second = jooble.collect(make_client(router, min_interval=0), SEARCH)
    assert first.title == "Backend Engineer" and first.external_id == "-812345678901234567"
    assert "Python" in first.description and second.remote is True
    assert router.requests[-1].method == "POST"


def test_usajobs_sends_required_headers(keys):
    router = Router(
        {"data.usajobs.gov/api/search": httpx.Response(200, json=fixture("usajobs_search.json"))}
    )
    (posting,) = usajobs.collect(make_client(router, min_interval=0), SEARCH)
    assert posting.title == "IT Specialist (APPSW)" and posting.employment_type == "full_time"
    assert (posting.salary_min, posting.salary_max) == (86962, 113047)
    assert "Write Python code." in posting.description
    request = router.requests[-1]
    assert request.headers["User-Agent"] == "me@example.com"
    assert request.headers["Authorization-Key"] == "ukey"


DISALLOW_ALL = httpx.Response(200, text="User-agent: *\nDisallow: /\n")


def test_exempt_api_host_is_called_despite_robots_txt(keys):
    """api.adzuna.com/robots.txt says 'Disallow: /' (2026-11-26); the owner exempted this
    keyed API, so it's called (rate limit still applies) and robots.txt isn't fetched."""
    router = Router(
        {
            "api.adzuna.com/robots.txt": DISALLOW_ALL,
            "api.adzuna.com/v1/api/jobs/us/search/1": httpx.Response(
                200, json=fixture("adzuna_search.json")
            ),
        }
    )
    assert len(adzuna.collect(make_client(router, min_interval=0), SEARCH)) == 2
    assert "api.adzuna.com/robots.txt" not in router.paths()


def test_robots_blocked_feed_is_skipped_quietly(auth_client, keys, monkeypatch):
    """A feed whose (non-exempt) host disallows us records a skip, not a failure."""
    from app.agents import orchestrator

    routes = {"jooble.org/robots.txt": DISALLOW_ALL}
    client = make_client(Router(routes), min_interval=0, max_retries=0)
    monkeypatch.setattr(polite_fetch, "get_client", lambda: client)
    monkeypatch.setattr(orchestrator, "search_context", lambda db: SEARCH)
    monkeypatch.setattr(orchestrator, "configured_feeds", lambda: [orchestrator.FEEDS["jooble"]])

    auth_client.post("/api/runs", json={"scope": "all"})
    run = auth_client.get("/api/runs").json()[0]
    assert run["status"] == "succeeded"
    with SessionLocal() as db:
        agent = db.scalar(select(AgentRun).where(AgentRun.agent == "feed.jooble"))
    assert agent.status == "succeeded" and "robots.txt" in agent.stats["skipped"]
