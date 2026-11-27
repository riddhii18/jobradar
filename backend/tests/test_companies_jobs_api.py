import json

import pytest

from app import cli
from app.ats import detect_ats
from app.db import SessionLocal
from app.models import Company


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://boards.greenhouse.io/stripe", ("greenhouse", "stripe")),
        ("https://job-boards.greenhouse.io/Figma/jobs/123?gh_jid=123", ("greenhouse", "figma")),
        ("boards.greenhouse.io/embed/job_board?for=acme", ("greenhouse", "acme")),
        ("https://jobs.lever.co/palantir/6ed76ce8-4156", ("lever", "palantir")),
        ("http://jobs.lever.co/plaid", ("lever", "plaid")),
        ("https://boards.greenhouse.io/", None),
        ("https://www.linkedin.com/jobs/view/123", None),
        ("https://greenhouse.io.evil.com/stripe", None),
        ("https://careers.example.com", None),
    ],
)
def test_detect_ats(url, expected):
    assert detect_ats(url) == expected


def test_add_company_by_url_and_toggle(auth_client):
    r = auth_client.post("/api/companies", json={"careers_url": "https://jobs.lever.co/plaid"})
    assert r.status_code == 201, r.text
    company = r.json()
    assert (company["ats"], company["ats_token"], company["name"]) == ("lever", "plaid", "Plaid")
    assert company["discovered_via"] == "manual" and company["watch"]

    again = auth_client.post("/api/companies", json={"careers_url": "jobs.lever.co/plaid/abc"})
    assert again.status_code == 409

    bad = auth_client.post("/api/companies", json={"careers_url": "https://example.com/jobs"})
    assert bad.status_code == 422

    r = auth_client.patch(
        f"/api/companies/{company['id']}", json={"watch": False, "enabled": False}
    )
    assert (r.json()["watch"], r.json()["enabled"]) == (False, False)
    assert auth_client.get("/api/companies", params={"enabled": True}).json() == []


def test_companies_need_login(client):
    assert client.get("/api/companies").status_code == 401


def test_seed_companies_is_idempotent(tmp_path):
    seed = tmp_path / "companies.json"
    seed.write_text(
        json.dumps(
            [
                {"name": "Stripe", "ats": "greenhouse", "token": "stripe"},
                {"name": "Plaid", "ats": "lever", "token": "plaid"},
            ]
        )
    )
    assert cli.seed_companies(seed) == 2
    assert cli.seed_companies(seed) == 0
    with SessionLocal() as db:
        assert db.query(Company).count() == 2


def test_real_seed_file_is_valid():
    entries = json.loads(cli.SEED_FILE.read_text(encoding="utf-8"))
    keys = [(e["ats"], e["token"]) for e in entries]
    assert len(keys) == len(set(keys)) and len(keys) >= 100
    assert {e["ats"] for e in entries} <= {"greenhouse", "lever"}
    assert all(e["name"] for e in entries)


def test_jobs_list_filters_and_detail(auth_client):
    from tests.test_organizer import posting

    with SessionLocal() as db:
        company = Company(
            name="Acme", ats="greenhouse", ats_token="acme", tier=2, discovered_via="seed",
            watch=False, enabled=True, consecutive_failures=0,
        )  # fmt: skip
        db.add(company)
        db.commit()
        cid = company.id
    from tests.test_organizer import poll

    poll(cid, [posting("1", "Backend Engineer"), posting("2", "Product Designer")])

    page = auth_client.get("/api/jobs").json()
    assert page["total"] == 2 and len(page["items"]) == 2
    assert "description" not in page["items"][0]

    found = auth_client.get("/api/jobs", params={"q": "backend"}).json()
    assert [j["title"] for j in found["items"]] == ["Backend Engineer"]

    assert auth_client.get("/api/jobs", params={"source": "lever"}).json()["total"] == 0
    assert auth_client.get("/api/jobs", params={"company_id": cid}).json()["total"] == 2
    assert auth_client.get("/api/jobs", params={"page_size": 1, "page": 2}).json()["items"]

    job_id = page["items"][0]["id"]
    detail = auth_client.get(f"/api/jobs/{job_id}").json()
    assert detail["description"] == "Build things."
    assert auth_client.get("/api/jobs/99999").status_code == 404
