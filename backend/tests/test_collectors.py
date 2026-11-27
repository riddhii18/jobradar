import httpx
import pytest

from app.agents.sources import greenhouse, lever
from app.agents.sources.base import employment_type
from app.text import html_to_text
from tests.fakes import Router, board_routes, make_client


@pytest.fixture
def client():
    return make_client(Router(board_routes()), min_interval=0)


def test_greenhouse_collector_maps_recorded_board(client):
    postings = greenhouse.collect(client, "figma", "Figma")

    assert len(postings) == 3
    first = postings[0]
    assert first.source == "greenhouse"
    assert first.external_id == "5426468004"
    assert first.company_name == "Figma"
    assert first.title == "Account Executive, Enterprise"
    assert first.location == "San Francisco, CA • New York, NY • United States"
    assert first.apply_url.startswith("https://boards.greenhouse.io/figma/jobs/5426468004")
    assert first.posted_at.year == 2025
    # The escaped HTML became clean text.
    assert first.description.startswith("Figma is growing our team")
    assert "<" not in first.description and "&lt;" not in first.description


def test_lever_collector_maps_recorded_board(client):
    postings = lever.collect(client, "palantir", "Palantir")

    assert [p.remote for p in postings] == [False, False, True]  # hybrid, onsite, remote
    first = postings[0]
    assert first.source == "lever"
    assert first.external_id == "6ed76ce8-4156-4b60-b120-403538bd66cd"
    assert first.title == "Administrative Business Partner"
    assert first.location == "Singapore, Singapore"
    assert first.employment_type == "full_time"
    assert (first.salary_min, first.salary_max, first.salary_currency) == (120000, 150000, "USD")
    assert first.apply_url == "https://jobs.lever.co/palantir/6ed76ce8-4156-4b60-b120-403538bd66cd"
    assert "What We Require" in first.description  # the "lists" sections are included
    assert "<" not in first.description
    assert postings[2].employment_type is None  # "Scholarship" isn't one of our types


def test_lever_unknown_board_raises():
    router = Router({"api.lever.co/v0/postings/nope": httpx.Response(200, json={"ok": False})})
    with pytest.raises(ValueError):
        lever.collect(make_client(router, min_interval=0), "nope", "Nope")


def test_greenhouse_skips_invalid_postings_instead_of_failing():
    board = {"jobs": [{"id": 1, "title": ""}, {"id": 2, "title": "Engineer"}]}
    router = Router({"boards-api.greenhouse.io/v1/boards/x/jobs": httpx.Response(200, json=board)})
    postings = greenhouse.collect(make_client(router, min_interval=0), "x", "X")
    assert [p.external_id for p in postings] == ["2"]


def test_html_to_text_keeps_structure():
    markup = "<h2>About</h2><p>We build&nbsp;things.</p><ul><li>Python</li><li>SQL</li></ul>"
    assert html_to_text(markup) == "About\n\nWe build things.\n\n- Python\n- SQL"
    assert html_to_text("&lt;p&gt;Hi &amp;amp; bye&lt;/p&gt;") == "Hi & bye"
    assert html_to_text("<script>x()</script><p>ok</p>") == "ok"


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Full-time", "full_time"),
        ("Full Time", "full_time"),
        ("Intern", "internship"),
        ("Part-time", "part_time"),
        ("Contract", "contract"),
        ("Scholarship", None),
        (None, None),
    ],
)
def test_employment_type_normalisation(raw, expected):
    assert employment_type(raw) == expected


def test_very_long_location_is_capped():
    from app.agents.sources.base import RawPosting

    p = RawPosting(
        source="greenhouse", external_id="1", company_name="X", title="T", location="City, " * 120
    )
    assert len(p.location) == 500 and p.location.endswith("...")
