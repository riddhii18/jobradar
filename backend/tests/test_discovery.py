"""Discovery (URL -> candidate -> verified company) and the Common Crawl seed agent."""

import httpx
import pytest
from sqlalchemy import select

from app import cli
from app.agents import commoncrawl, discovery
from app.db import SessionLocal
from app.http import polite_fetch
from app.models import Company, DiscoveryCandidate
from tests.fakes import FIXTURES, Router, fixture, make_client

CC_API = "index.commoncrawl.org/CC-MAIN-2026-47-index"


def add_company(ats: str, token: str) -> None:
    with SessionLocal() as db:
        db.add(
            Company(
                name=token,
                ats=ats,
                ats_token=token,
                tier=2,
                discovered_via="seed",
                watch=False,
                enabled=True,
                consecutive_failures=0,
            )
        )
        db.commit()


def candidates() -> dict[tuple[str, str], DiscoveryCandidate]:
    with SessionLocal() as db:
        return {(c.ats, c.ats_token): c for c in db.scalars(select(DiscoveryCandidate))}


def test_record_urls_queues_only_unknown_boards():
    add_company("greenhouse", "figma")
    urls = [
        "https://boards.greenhouse.io/figma/jobs/1",  # already a company
        "https://jobs.ashbyhq.com/scout-ai/7da1/application?utm_source=Simplify",
        "https://jobs.ashbyhq.com/scout-ai/other-job",  # same board twice
        "https://sonos.wd1.myworkdayjobs.com/Sonos/job/Boston-MA/X_R1",
        "https://www.amazon.jobs/jobs/10612860/apply",  # not an ATS we know
        None,
    ]
    with SessionLocal() as db:
        added = discovery.record_urls(db, urls, "github", {urls[1]: "Scout AI"})
        db.commit()
        again = discovery.record_urls(db, urls, "github")  # second time: nothing new
    assert (added, again) == (2, 0)
    found = candidates()
    assert set(found) == {("ashby", "scout-ai"), ("workday", "sonos.wd1/sonos")}
    assert found[("ashby", "scout-ai")].name_hint == "Scout AI"
    assert found[("ashby", "scout-ai")].status == "pending"


def test_record_rejects_unknown_source_label():
    with SessionLocal() as db, pytest.raises(ValueError):
        discovery.record_urls(db, ["https://jobs.lever.co/x"], "somewhere")


def test_urls_in_text():
    text = "Apply on company site: https://jobs.lever.co/acme/123. Or (https://x.com/a)."
    assert discovery.urls_in_text(text) == ["https://jobs.lever.co/acme/123", "https://x.com/a"]


def test_verify_pending_adds_live_boards_and_remembers_dead_ones():
    with SessionLocal() as db:
        discovery.record_urls(
            db,
            [
                "https://job-boards.greenhouse.io/newco",
                "https://jobs.lever.co/deadco",
                "https://jobs.ashbyhq.com/flaky",
                "https://jobs.smartrecruiters.com/Blocked",
            ],
            "commoncrawl",
            {"https://jobs.ashbyhq.com/flaky": "Flaky Inc"},
        )
        db.commit()
    robots = "User-agent: *\nDisallow: /\n"
    router = Router(
        {
            "boards-api.greenhouse.io/v1/boards/newco": httpx.Response(200, json={"name": "NewCo"}),
            "api.lever.co/v0/postings/deadco": httpx.Response(404, json={"ok": False}),
            "api.ashbyhq.com/posting-api/job-board/flaky": httpx.Response(503),
            "api.smartrecruiters.com/robots.txt": httpx.Response(200, text=robots),
        }
    )
    client = make_client(router, min_interval=0, max_retries=0)

    with SessionLocal() as db:
        stats = discovery.verify_pending(db, client, limit=10)

    assert stats.as_dict() == {
        "checked": 4,
        "verified": 1,
        "rejected": 1,
        "blocked": 1,
        "errors": 1,
    }
    with SessionLocal() as db:
        company = db.scalar(select(Company))
        assert (company.name, company.ats, company.ats_token) == ("NewCo", "greenhouse", "newco")
        assert (company.tier, company.discovered_via, company.enabled) == (3, "commoncrawl", True)
        assert company.careers_url == "https://job-boards.greenhouse.io/newco"
    found = candidates()
    assert found[("greenhouse", "newco")].status == "verified"
    assert found[("lever", "deadco")].status == "rejected"
    assert found[("smartrecruiters", "Blocked")].status == "blocked"
    assert found[("ashby", "flaky")].status == "pending"  # retried later...

    with SessionLocal() as db:  # ...until MAX_ATTEMPTS, then given up on
        for _ in range(discovery.MAX_ATTEMPTS - 1):
            discovery.verify_pending(db, client, limit=10)
    assert candidates()[("ashby", "flaky")].status == "rejected"


def test_verified_board_without_api_name_uses_the_hint():
    with SessionLocal() as db:
        discovery.record_urls(
            db,
            ["https://jobs.lever.co/scale-ai/1"],
            "github",
            {"https://jobs.lever.co/scale-ai/1": "Scale AI"},
        )
        db.commit()
    router = Router({"api.lever.co/v0/postings/scale-ai": httpx.Response(200, json=[])})
    with SessionLocal() as db:
        discovery.verify_pending(db, make_client(router, min_interval=0), limit=5)
        assert db.scalar(select(Company.name)) == "Scale AI"
    assert discovery.display_name("workday", "acme-corp.wd5/careers") == "Acme Corp"


def test_linkedin_pasted_text_feeds_discovery(auth_client, fake_llm):
    fake_llm.reply_json({"title": "Engineer", "company": "Acme", "description": "Build things."})
    text = "Engineer at Acme. Apply: https://jobs.lever.co/acme/abc-123 #hiring"
    r = auth_client.post(
        "/api/linkedin", json={"url": "https://www.linkedin.com/jobs/view/4012345678", "text": text}
    )
    assert r.status_code == 201, r.text
    cand = candidates()[("lever", "acme")]
    assert (cand.discovered_via, cand.name_hint) == ("linkedin", "Acme")


def test_add_company_accepts_new_ats_urls(auth_client):
    r = auth_client.post("/api/companies", json={"careers_url": "https://jobs.ashbyhq.com/ramp"})
    assert r.status_code == 201, r.text
    assert (r.json()["ats"], r.json()["name"], r.json()["tier"]) == ("ashby", "Ramp", 1)
    r = auth_client.get("/api/companies/summary")
    assert r.json()["by_ats"] == {"ashby": 1} and r.json()["by_discovered_via"] == {"manual": 1}
    assert auth_client.get("/api/companies?ats=ashby&tier=1").json()[0]["ats_token"] == "ramp"


# ---------- Common Crawl ----------


def cc_router(robots: str | None = None) -> Router:
    pages = [(FIXTURES / f"commoncrawl_greenhouse_page{i}.jsonl").read_text() for i in (0, 1)]

    def cdx(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        if params.get("url") == "job-boards.greenhouse.io/*":
            return httpx.Response(200, json={"pages": 0})
        if params.get("showNumPages") == "true":
            return httpx.Response(200, json=fixture("commoncrawl_numpages.json"))
        assert params["output"] == "json" and params["fl"] == "url"
        return httpx.Response(200, text=pages[int(params["page"])])

    routes = {
        "index.commoncrawl.org/collinfo.json": httpx.Response(
            200, json=fixture("commoncrawl_collinfo.json")
        ),
        CC_API: cdx,
    }
    if robots is not None:
        routes["index.commoncrawl.org/robots.txt"] = httpx.Response(200, text=robots)
    return Router(routes)


def test_commoncrawl_seed_queues_unique_new_tokens():
    add_company("greenhouse", "figma")
    router = cc_router()
    with SessionLocal() as db:
        stats = commoncrawl.seed(db, make_client(router, min_interval=0), ["greenhouse"], limit=2)
    assert stats.index == "CC-MAIN-2026-47"
    assert stats.urls_seen == 9
    assert stats.boards_found == 4  # figma, newco, embedco, thirdco ("robots.txt" isn't one)
    assert stats.queued == 2  # the limit; figma was known already
    assert set(candidates()) == {("greenhouse", "newco"), ("greenhouse", "embedco")}
    assert all(c.discovered_via == "commoncrawl" for c in candidates().values())
    assert any("showNumPages=true" in str(r.url) for r in router.requests)


def test_commoncrawl_index_is_an_exempt_api_host():
    """index.commoncrawl.org/robots.txt (2026-11-26) disallows the CDX API for crawlers, but
    the owner put the host on the documented API allowlist: robots.txt isn't even fetched."""
    robots = (FIXTURES / "commoncrawl_robots.txt").read_text()
    router = cc_router(robots)
    with SessionLocal() as db:
        stats = commoncrawl.seed(db, make_client(router, min_interval=0), ["greenhouse"], limit=5)
    assert stats.blocked == [] and stats.queued == 4
    assert "index.commoncrawl.org/robots.txt" not in router.paths()


def test_commoncrawl_without_the_exemption_respects_robots_txt(monkeypatch):
    monkeypatch.setattr(polite_fetch, "ROBOTS_EXEMPT_API_HOSTS", {})
    router = cc_router((FIXTURES / "commoncrawl_robots.txt").read_text())
    with SessionLocal() as db:
        stats = commoncrawl.seed(db, make_client(router, min_interval=0), ["greenhouse"], limit=5)
    # Python's robotparser applies the first matching rule ("Disallow: /"), so even
    # collinfo.json is refused; the CDX API is never asked.
    assert stats.blocked == [commoncrawl.COLLINFO]
    assert router.paths() == ["index.commoncrawl.org/robots.txt"]


def test_robots_exemptions_are_the_owners_list():
    hosts = polite_fetch.ROBOTS_EXEMPT_API_HOSTS
    assert set(hosts) == {
        "api.adzuna.com",
        "data.usajobs.gov",
        "index.commoncrawl.org",
        "data.commoncrawl.org",
    }
    assert all(len(reason) > 20 for reason in hosts.values())  # every entry says why
    assert "api.smartrecruiters.com" not in hosts  # stays robots-blocked


def test_cli_discover_commoncrawl(monkeypatch, capsys):
    client = make_client(cc_router(), min_interval=0)
    monkeypatch.setattr(commoncrawl, "make_client", lambda: client)
    cli.discover_commoncrawl(["greenhouse"], limit=200, max_pages=None)
    assert "4 boards, 4 new queued" in capsys.readouterr().out


def test_verify_discoveries_task_uses_shared_client(monkeypatch):
    from app.worker import verify_discoveries

    with SessionLocal() as db:
        discovery.record_urls(db, ["https://jobs.lever.co/acme"], "manual")
        db.commit()
    router = Router({"api.lever.co/v0/postings/acme": httpx.Response(200, json=[])})
    client = make_client(router, min_interval=0)
    monkeypatch.setattr(polite_fetch, "get_client", lambda: client)
    assert verify_discoveries.delay(5).get()["verified"] == 1


def test_unavailable_robots_txt_is_retried_not_blocked():
    """A 429 on robots.txt (Workday throttling) is temporary: the board stays pending."""
    with SessionLocal() as db:
        discovery.record_urls(db, ["https://acme.wd5.myworkdayjobs.com/careers"], "github")
        db.commit()
    router = Router({"acme.wd5.myworkdayjobs.com/robots.txt": httpx.Response(429)})
    client = make_client(router, min_interval=0, max_retries=0)
    with SessionLocal() as db:
        discovery.verify_pending(db, client, limit=10)
    cand = next(iter(candidates().values()))
    assert cand.status == "pending"
    assert "robots.txt unavailable" in cand.error
