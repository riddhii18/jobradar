import pytest

from app.agents.linkedin_reader import linkedin_job_id
from app.db import SessionLocal
from app.http import polite_fetch
from app.models import Job, LLMCall

JOB_TEXT = (
    "Software Engineer, New Grad\nAcme Inc. · New York, NY (Hybrid)\nFull-time\n"
    "About the job: you will build backend services in Python and Postgres. "
    "Show more  Apply  Save  32 applicants"
)
EXTRACTED = {
    "title": "Software Engineer, New Grad",
    "company": "Acme Inc.",
    "location": "New York, NY",
    "remote": False,
    "employment_type": "full_time",
    "requirements": ["Python", "Postgres"],
    "description": "About the job: you will build backend services in Python and Postgres.",
}


@pytest.mark.parametrize(
    "url,job_id",
    [
        ("https://www.linkedin.com/jobs/view/4012345678/", "4012345678"),
        ("https://www.linkedin.com/jobs/view/swe-at-acme-4012345678?trk=x", "4012345678"),
        ("https://linkedin.com/jobs/collections/?currentJobId=4012345678", "4012345678"),
        ("linkedin.com/jobs/view/4012345678", "4012345678"),
    ],
)  # fmt: skip
def test_linkedin_job_id(url, job_id):
    assert linkedin_job_id(url) == job_id


@pytest.mark.parametrize(
    "url",
    [
        "https://www.linkedin.com/in/someone",
        "https://www.linkedin.com.evil.com/jobs/view/4012345678",
        "https://example.com/jobs/view/4012345678",
        "https://www.linkedin.com/jobs/search/?keywords=python",
        "javascript:alert(1)//linkedin.com/jobs/view/4012345678",
    ],
)
def test_linkedin_job_id_rejects(url):
    with pytest.raises(ValueError):
        linkedin_job_id(url)


def test_submit_saves_job_and_never_fetches(auth_client, fake_llm, monkeypatch):
    def no_fetch():
        raise AssertionError("LinkedIn links must never be fetched")

    monkeypatch.setattr(polite_fetch, "get_client", no_fetch)
    fake_llm.reply_json(EXTRACTED)
    url = "https://www.linkedin.com/jobs/view/software-engineer-4012345678/?refId=abc"
    r = auth_client.post("/api/linkedin", json={"url": url, "text": JOB_TEXT})

    assert r.status_code == 201, r.text
    body = r.json()
    job = body["job"]
    assert job["source"] == "linkedin_manual" and job["external_id"] == "4012345678"
    assert job["title"] == "Software Engineer, New Grad" and job["company_name"] == "Acme Inc."
    assert job["apply_url"] == "https://www.linkedin.com/jobs/view/4012345678/"
    assert job["employment_type"] == "full_time" and job["remote"] is False
    assert "Key requirements:\n- Python\n- Postgres" in job["description"]
    assert body["requirements"] == ["Python", "Postgres"]
    with SessionLocal() as db:
        assert db.query(LLMCall).filter_by(purpose="linkedin_reader").count() == 1

    # Sharing the same link again updates the job instead of adding a second one.
    fake_llm.reply_json({**EXTRACTED, "title": "Software Engineer I"})
    r = auth_client.post("/api/linkedin", json={"url": url, "text": JOB_TEXT})
    assert r.json()["job"]["title"] == "Software Engineer I"
    with SessionLocal() as db:
        assert db.query(Job).count() == 1


def test_submit_rejects_non_linkedin_url_without_llm_call(auth_client, fake_llm):
    r = auth_client.post(
        "/api/linkedin", json={"url": "https://example.com/jobs/view/1234567", "text": JOB_TEXT}
    )
    assert r.status_code == 422
    assert fake_llm.calls == []


def test_submit_reports_llm_failure(auth_client, fake_llm):
    fake_llm.replies += ["not json", "still not json"]  # primary and fallback both fail
    r = auth_client.post(
        "/api/linkedin",
        json={"url": "https://www.linkedin.com/jobs/view/4012345678", "text": JOB_TEXT},
    )
    assert r.status_code == 502
    with SessionLocal() as db:
        assert db.query(Job).count() == 0


def test_bearer_token_works_for_the_shortcut(client, fake_llm):
    from app.models import User
    from app.security import create_session

    with SessionLocal() as db:
        token = create_session(db, db.query(User).one(), days=365)
    fake_llm.reply_json(EXTRACTED)
    r = client.post(
        "/api/linkedin",
        json={"url": "https://www.linkedin.com/jobs/view/4012345678", "text": JOB_TEXT},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 201
    assert (
        client.post("/api/linkedin", json={}, headers={"Authorization": "Bearer nope"}).status_code
        == 401
    )
