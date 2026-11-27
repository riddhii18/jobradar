"""Career-Page Reader: saved HTML, a fake browser, a fake LLM. No Chromium, no live HTTP."""

from contextlib import contextmanager

import httpx
import pytest
from sqlalchemy import select

from app.agents import career_pages
from app.agents.career_pages import clean_html, next_pages, read_company
from app.db import SessionLocal, utcnow
from app.http import polite_fetch
from app.models import AgentRun, Company, DiscoveryCandidate, Job
from tests.fakes import FIXTURES, FakeClock, Router, make_client

URL = "https://hooli.example.com/careers"
PAGE_1 = (FIXTURES / "careers_page_1.html").read_text(encoding="utf-8")
PAGE_2 = '<html><body><a href="/careers/jobs/104-sre">Site Reliability Engineer</a></body></html>'
EXTRACTED = {
    "jobs": [
        {"title": "Backend Engineer", "location": "New York, NY",
         "url": "/careers/jobs/101-backend-engineer", "team": "Engineering"},
        {"title": "Frontend Engineer", "location": "Remote (US)",
         "url": "https://hooli.example.com/careers/jobs/102-frontend-engineer", "team": None},
        {"title": "Data Analyst", "location": "Austin, TX", "url": None, "team": "Data"},
    ]
}  # fmt: skip


class FakeBrowser:
    def __init__(self, pages: dict[str, str]) -> None:
        self.pages = pages
        self.rendered: list[str] = []

    def render(self, url: str) -> str:
        self.rendered.append(url)
        return self.pages[url]


@pytest.fixture
def company() -> int:
    with SessionLocal() as db:
        c = Company(name="Hooli", ats="custom", ats_token="hooli.example.com/careers",
                    careers_url=URL, watch=True, enabled=True, tier=1)  # fmt: skip
        db.add(c)
        db.commit()
        return c.id


def test_clean_html_keeps_text_and_absolute_links():
    page = clean_html(PAGE_1, URL)
    assert "Backend Engineer" in page.text and "New York, NY" in page.text
    assert "__STATE__" not in page.text and "icon" not in page.text
    assert "enable JavaScript" not in page.text and "font-family" not in page.text
    urls = [u for _, u in page.links]
    assert "https://hooli.example.com/careers/jobs/101-backend-engineer" in urls
    assert "https://hooli.example.com/careers/jobs/103-data-analyst" in urls  # #fragment gone
    assert not any(u.startswith("javascript:") for u in urls)
    assert next_pages(page, URL, {URL}) == ["https://hooli.example.com/careers?page=2"]


def run_read(company_id, browser, client, fake_llm, replies):
    for reply in replies:
        fake_llm.reply_json(reply)
    with SessionLocal() as db:
        c = db.get(Company, company_id)
        result = read_company(db, c, browser, client, utcnow())
        db.commit()
        return result


def test_first_read_extracts_jobs_and_queues_linked_boards(company, fake_llm):
    browser = FakeBrowser({URL: PAGE_1, f"{URL}?page=2": PAGE_2})
    client = make_client(Router())
    result = run_read(company, browser, client, fake_llm, [EXTRACTED])
    assert browser.rendered == [URL, f"{URL}?page=2"]
    assert result.as_dict() == {
        "pages": 2, "unchanged": False, "jobs_found": 3, "new": 3, "updated": 0,
        "deactivated": 0, "boards_discovered": 1,
    }  # fmt: skip
    with SessionLocal() as db:
        jobs = db.scalars(select(Job).order_by(Job.id)).all()
        assert [j.source for j in jobs] == ["career_page"] * 3
        assert jobs[0].apply_url == "https://hooli.example.com/careers/jobs/101-backend-engineer"
        assert jobs[2].apply_url == URL  # no own link: the careers page
        assert all(j.company_id == company for j in jobs)
        assert db.scalar(select(DiscoveryCandidate.ats_token)) == "hooli"
        assert db.get(Company, company).page_hash is not None


def test_unchanged_page_costs_no_llm_call(company, fake_llm):
    browser = FakeBrowser({URL: PAGE_1, f"{URL}?page=2": PAGE_2})
    client = make_client(Router())
    run_read(company, browser, client, fake_llm, [EXTRACTED])
    calls = len(fake_llm.calls)
    again = run_read(company, browser, client, fake_llm, [])
    assert again.unchanged is True and len(fake_llm.calls) == calls


def test_changed_page_adds_new_and_deactivates_vanished(company, fake_llm):
    client = make_client(Router())
    run_read(company, FakeBrowser({URL: PAGE_1, f"{URL}?page=2": PAGE_2}), client,
             fake_llm, [EXTRACTED])  # fmt: skip
    changed = PAGE_1.replace("Frontend Engineer", "Mobile Engineer")
    now_listed = {"jobs": [EXTRACTED["jobs"][0], {"title": "Mobile Engineer", "url": "/m/1"}]}
    result = run_read(company, FakeBrowser({URL: changed, f"{URL}?page=2": PAGE_2}), client,
                      fake_llm, [now_listed])  # fmt: skip
    assert (result.new, result.deactivated) == (1, 2)
    with SessionLocal() as db:
        active = db.scalars(select(Job.title).where(Job.active)).all()
    assert sorted(active) == ["Backend Engineer", "Mobile Engineer"]


def test_failed_extraction_keeps_the_old_hash(company, fake_llm):
    client = make_client(Router())
    with SessionLocal() as db:
        c = db.get(Company, company)
        fake_llm.replies += ["not json", "still not json"]  # primary and fallback model
        with pytest.raises(Exception, match="all models failed"):
            read_company(db, c, FakeBrowser({URL: PAGE_2}), client, utcnow())
        db.rollback()
        assert db.get(Company, company).page_hash is None


def test_robots_txt_is_checked_before_rendering(company, fake_llm):
    robots = httpx.Response(200, text="User-agent: *\nDisallow: /careers\n")
    client = make_client(Router({"hooli.example.com/robots.txt": robots}))
    browser = FakeBrowser({URL: PAGE_1})
    with SessionLocal() as db, pytest.raises(polite_fetch.RobotsDisallowed):
        read_company(db, db.get(Company, company), browser, client, utcnow())
    assert browser.rendered == []


def test_page_loads_wait_their_turn_per_host(company, fake_llm, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "career_page_min_interval_seconds", 10.0)
    clock = FakeClock()
    client = make_client(Router(), clock=clock)
    browser = FakeBrowser({URL: PAGE_1, f"{URL}?page=2": PAGE_2})
    run_read(company, browser, client, fake_llm, [EXTRACTED])
    assert 10.0 in clock.sleeps  # the second page waited for the first


def test_page_and_char_caps(company, fake_llm, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "career_page_max_pages", 1)
    monkeypatch.setattr(get_settings(), "career_page_max_chars", 500)
    browser = FakeBrowser({URL: PAGE_1})
    seen = []
    real = career_pages.complete_structured

    def spy(db, **kwargs):
        seen.append(kwargs["user_input"])
        return real(db, **kwargs)

    monkeypatch.setattr(career_pages, "complete_structured", spy)
    run_read(company, browser, make_client(Router()), fake_llm, [EXTRACTED])
    assert browser.rendered == [URL]
    assert len(seen[0]) < 500 + 200  # page text capped; header lines on top


def test_run_reads_watched_custom_pages(auth_client, company, fake_llm, monkeypatch):
    browser = FakeBrowser({URL: PAGE_1, f"{URL}?page=2": PAGE_2})

    @contextmanager
    def fake_open():
        yield browser

    monkeypatch.setattr(career_pages, "open_browser", fake_open)
    client = make_client(Router())
    monkeypatch.setattr(polite_fetch, "get_client", lambda: client)
    fake_llm.reply_json(EXTRACTED)
    auth_client.post("/api/runs", json={})
    run = auth_client.get("/api/runs").json()[0]
    assert run["status"] == "succeeded" and run["stats"]["career_pages_read"] == 1
    with SessionLocal() as db:
        agent = db.scalar(select(AgentRun).where(AgentRun.agent == "career_page"))
        assert agent.status == "succeeded" and agent.items_out == 3


def test_add_custom_careers_page(auth_client):
    body = {"careers_url": "https://www.initech.example/jobs/", "name": "Initech"}
    assert auth_client.post("/api/companies", json=body).status_code == 422  # not an ATS
    out = auth_client.post("/api/companies", json={**body, "custom_page": True}).json()
    assert (out["ats"], out["ats_token"], out["watch"], out["tier"]) == (
        "custom", "www.initech.example/jobs", True, 1,
    )  # fmt: skip
    dup = auth_client.post("/api/companies", json={**body, "custom_page": True})
    assert dup.status_code == 409
    no_name = {"careers_url": "https://x.example/careers", "custom_page": True}
    assert auth_client.post("/api/companies", json=no_name).status_code == 422
