"""Ashby, Workday, SmartRecruiters and Workable collectors against fixtures.

Ashby, Workday and Workable fixtures were recorded from the live public APIs (through
PoliteClient) on 2026-11-26 and trimmed. SmartRecruiters' API is robots.txt-disallowed for
us, so its fixture is written from the API docs.
"""

import json
from datetime import UTC, datetime

import httpx
import pytest

from app.agents.sources import ashby, smartrecruiters, workable, workday
from app.http.polite_fetch import RobotsDisallowed
from tests.fakes import FIXTURES, Router, fixture, make_client

WD = "nvidia.wd5.myworkdayjobs.com/wday/cxs/nvidia/nvidiaexternalcareersite"
WD_TOKEN = "nvidia.wd5/nvidiaexternalcareersite"


def test_ashby_maps_recorded_board():
    router = Router(
        {
            "api.ashbyhq.com/posting-api/job-board/ramp": httpx.Response(
                200, json=fixture("ashby_ramp.json")
            )
        }
    )
    postings = ashby.collect(make_client(router, min_interval=0), "ramp", "Ramp")
    assert len(postings) == 3
    first = postings[0]
    assert first.source == "ashby"
    assert first.external_id == "34413f8d-26bf-4bbc-8ade-eb309a0e2245"
    assert first.title == "Software Engineer, Security, Cloud"  # leading space stripped
    assert first.location.startswith("New York, NY (HQ) • Remote (Canada)")
    assert first.remote is False  # workplaceType Hybrid wins over isRemote
    assert first.employment_type == "full_time"
    assert (first.salary_min, first.salary_max, first.salary_currency) == (211400, 290600, "USD")
    assert first.apply_url == "https://jobs.ashbyhq.com/ramp/34413f8d-26bf-4bbc-8ade-eb309a0e2245"
    assert first.description.startswith("ABOUT RAMP")
    assert first.posted_at == datetime(2026, 4, 7, 17, 12, 35, 753000, tzinfo=UTC)
    assert router.requests[-1].url.params["includeCompensation"] == "true"


def test_ashby_verify_unknown_board_raises():
    router = Router({})  # every path answers 404
    with pytest.raises(httpx.HTTPStatusError):
        ashby.verify(make_client(router, min_interval=0), "nope")


def test_workable_maps_recorded_board():
    url = "apply.workable.com/api/v1/widget/accounts/huggingface"
    router = Router({url: httpx.Response(200, json=fixture("workable_huggingface.json"))})
    client = make_client(router, min_interval=0)
    postings = workable.collect(client, "huggingface", "Hugging Face")
    assert len(postings) == 3
    first = postings[0]
    assert first.external_id == "81B46579FE"
    assert first.title == "Open-Source Machine Learning Engineer - EMEA Remote"
    assert first.remote is True and first.employment_type == "full_time"
    assert first.location.startswith("Paris")
    assert first.apply_url == "https://apply.workable.com/j/81B46579FE"
    assert first.posted_at == datetime(2026, 5, 29, tzinfo=UTC)
    assert "<" not in first.description and "Hugging Face" in first.description
    assert workable.verify(client, "huggingface") == "Hugging Face"


def workday_router(total: int, detail_calls: list[str]) -> Router:
    """A Workday tenant with `total` postings, served 20 per POST page."""
    template = fixture("workday_nvidia_page.json")["jobPostings"][0]
    detail = fixture("workday_nvidia_detail.json")

    def page(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert request.method == "POST" and body["limit"] == 20
        items = [
            {**template, "externalPath": f"/job/India-Bengaluru/Role_JR{i}"}
            for i in range(body["offset"], min(body["offset"] + 20, total))
        ]
        return httpx.Response(200, json={"total": total, "jobPostings": items})

    def transport(request: httpx.Request) -> httpx.Response:
        path = f"{request.url.host}{request.url.path}"
        if path == f"{WD}/jobs":
            return page(request)
        if path.startswith(f"{WD}/job/"):
            detail_calls.append(path.rsplit("/", 1)[-1])
            return httpx.Response(200, json=detail)
        return httpx.Response(404)

    return transport  # type: ignore[return-value]


def test_workday_pages_and_fetches_details_only_for_new_postings(monkeypatch):
    monkeypatch.setattr(workday, "MAX_DETAILS_PER_RUN", 5)
    calls: list[str] = []
    client = make_client(workday_router(45, calls), min_interval=0)
    known = frozenset({"Role_JR0", "Role_JR1"})

    postings = workday.collect(client, WD_TOKEN, "NVIDIA", known=known)

    # 45 listed over 3 pages; 2 known (listing only) + 5 new with details; 38 left for later.
    assert len(postings) == 7
    assert calls == ["Role_JR2", "Role_JR3", "Role_JR4", "Role_JR5", "Role_JR6"]
    listing_only = postings[0]
    assert listing_only.external_id == "Role_JR0"
    assert "description" not in listing_only.model_fields_set  # keeps the stored description
    full = postings[2]
    assert full.title == "Power Architecture Engineer"
    assert full.description.startswith("NVIDIA has continuously reinvented itself")
    assert full.employment_type == "full_time"
    assert full.apply_url.startswith(
        "https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite/"
    )
    assert full.posted_at is not None  # "Posted Today"


@pytest.mark.parametrize(
    "text,days",
    [
        ("Posted Today", 0),
        ("Posted Yesterday", 1),
        ("Posted 3 Days Ago", 3),
        ("Posted 30+ Days Ago", 30),
        ("", None),
    ],
)
def test_workday_posted_on(text, days):
    today = datetime(2026, 11, 26, tzinfo=UTC)
    got = workday.posted_on(text, today)
    assert (None if got is None else (today - got).days) == days


def sr_routes() -> dict:
    base = "api.smartrecruiters.com/v1/companies/AcmeCorp/postings"
    return {
        base: httpx.Response(200, json=fixture("smartrecruiters_acme_list.json")),
        f"{base}/744000012345": httpx.Response(
            200, json=fixture("smartrecruiters_acme_detail.json")
        ),
        f"{base}/744000012346": httpx.Response(
            200, json=fixture("smartrecruiters_acme_detail.json")
        ),
    }


def test_smartrecruiters_maps_documented_shape():
    router = Router(sr_routes())
    client = make_client(router, min_interval=0)
    postings = smartrecruiters.collect(
        client, "AcmeCorp", "Acme Corp", known=frozenset({"744000012346"})
    )
    first, second = postings
    assert first.title == "Backend Software Engineer" and first.location == "Austin, TX, US"
    assert first.employment_type == "full_time"
    assert "Build Python services." in first.description and "PostgreSQL" in first.description
    assert first.apply_url.startswith("https://jobs.smartrecruiters.com/AcmeCorp/744000012345")
    assert second.remote is True and second.location == "US (Remote)"
    assert "description" not in second.model_fields_set  # known: no detail call
    assert sum("/744000012346" in p for p in router.paths()) == 0


def test_smartrecruiters_is_refused_by_its_real_robots_txt():
    """api.smartrecruiters.com/robots.txt (2026-11-26) allows only LinkedInBot."""
    robots = "User-agent: LinkedInBot\nAllow: /v1/companies/\nUser-agent: *\nDisallow: /\n"
    routes = {**sr_routes(), "api.smartrecruiters.com/robots.txt": httpx.Response(200, text=robots)}
    client = make_client(Router(routes), min_interval=0)
    with pytest.raises(RobotsDisallowed):
        smartrecruiters.collect(client, "AcmeCorp", "Acme Corp")


def test_fixtures_are_trimmed():
    """Recorded fixtures stay small (a few postings each)."""
    for name in ("ashby_ramp.json", "workable_huggingface.json", "workday_nvidia_page.json"):
        assert (FIXTURES / name).stat().st_size < 80_000
