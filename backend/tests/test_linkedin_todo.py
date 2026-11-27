"""LinkedIn to-do tab: LinkedIn-only jobs, Easy-Apply helpers, paste-to-rescore."""

import pytest
from sqlalchemy import select

from app.agents import easy_apply
from app.agents.organizer import dedupe_hash
from app.db import SessionLocal, utcnow
from app.models import Job, JudgeCache, LinkedInHelper, LLMCall, Match, Resume, User
from app.preferences import get_or_create
from app.profile import CandidateProfile, profile_text
from tests.fakes import text_vector
from tests.files import SAMPLE_PROFILE

JUDGEMENT = {
    "match_score": 90, "recommendation": "strong", "level_fit": "good",
    "matched_skills": ["Python"], "missing_skills": [], "sponsorship": "unknown",
    "reasons": ["Python backend work", "Entry level"], "ai_pick": False,
}  # fmt: skip
HELP = {
    "why_fit": "I built FastAPI services backed by PostgreSQL in my internship, which is the "
    "core of this backend role.",
    "skill_years": [{"skill": "Python", "years": 2}, {"skill": "PostgreSQL", "years": 1}],
}


@pytest.fixture
def todo_jobs() -> dict[str, int]:
    """An active resume, two LinkedIn-only jobs (one scored) and one matched copy."""
    profile = CandidateProfile.model_validate(SAMPLE_PROFILE)
    with SessionLocal() as db:
        user = db.scalar(select(User))
        get_or_create(db, user.id)
        resume = Resume(
            user_id=user.id, version=1, filename="r.pdf", file_path="r.pdf",
            content_type="application/pdf", status="parsed", parsed_profile=SAMPLE_PROFILE,
            overrides={}, embedding=text_vector(profile_text(profile)), is_active=True,
        )  # fmt: skip
        db.add(resume)
        ids = {}
        for ext, title, resolution in [
            ("1", "Backend Engineer", "linkedin_only"),
            ("2", "Data Engineer", "linkedin_only"),
            ("3", "Platform Engineer", "matched"),
        ]:
            job = Job(
                source="linkedin_alert", external_id=ext, company_name="Acme", title=title,
                location="Seattle, WA", description=f"{title} at Acme (Seattle, WA).",
                dedupe_hash=dedupe_hash("Acme", title, "Seattle"), snippet_only=True,
                resolution=resolution, employment_type="full_time",
            )  # fmt: skip
            db.add(job)
            db.flush()
            ids[title] = job.id
        db.add(
            Match(resume_id=resume.id, job_id=ids["Data Engineer"], filter_result="pass",
                  retrieval_score=40.0, rerank_score=50.0, final_score=66.0, label="possible")
        )  # fmt: skip
        db.commit()
    return ids


def test_todo_lists_linkedin_only_jobs_best_first(auth_client, todo_jobs):
    items = auth_client.get("/api/linkedin/todo").json()
    assert [i["job"]["title"] for i in items] == ["Data Engineer", "Backend Engineer"]
    assert items[0]["score"] == 66.0 and items[0]["provisional"] is True  # snippet only
    assert items[1]["score"] is None and items[1]["helper"] is None

    auth_client.put(f"/api/jobs/{todo_jobs['Data Engineer']}/status", json={"status": "applied"})
    assert [i["job"]["title"] for i in auth_client.get("/api/linkedin/todo").json()] == [
        "Backend Engineer"
    ]
    assert len(auth_client.get("/api/linkedin/todo?show_applied=true").json()) == 2


def test_helper_is_generated_once_and_facts_come_from_settings(auth_client, todo_jobs, fake_llm):
    job_id = todo_jobs["Backend Engineer"]
    fake_llm.reply_json(HELP)
    first = auth_client.post(f"/api/linkedin/todo/{job_id}/helper").json()
    second = auth_client.post(f"/api/linkedin/todo/{job_id}/helper").json()
    assert first == second and len(fake_llm.calls) == 1  # cached
    assert first["why_fit"].startswith("I built FastAPI")
    answers = {a["question"]: a["answer"] for a in first["answers"]}
    assert answers["Will you now or in the future require visa sponsorship?"] == "No."
    assert answers["When can you start?"].startswith("After I graduate in May 2027")
    assert answers["How many years of experience do you have with Python?"] == "2"
    assert answers["Are you willing to relocate to Seattle, WA?"] == "Yes."
    listed = auth_client.get("/api/linkedin/todo").json()
    assert next(i for i in listed if i["job"]["id"] == job_id)["helper"] == first


def test_helper_only_for_linkedin_jobs(auth_client, todo_jobs):
    with SessionLocal() as db:
        job = Job(source="greenhouse", external_id="g", company_name="A", title="T",
                  description="", dedupe_hash="h")  # fmt: skip
        db.add(job)
        db.commit()
        job_id = job.id
    assert auth_client.post(f"/api/linkedin/todo/{job_id}/helper").status_code == 404


def test_pasting_the_description_rescores_with_a_fresh_judgement(auth_client, todo_jobs, fake_llm):
    job_id = todo_jobs["Backend Engineer"]
    with SessionLocal() as db:
        resume_id = db.scalar(select(Resume.id))
        job = db.get(Job, job_id)
        # A judgement made from the snippet, and answers prepared from it.
        db.add(JudgeCache(resume_id=resume_id, dedupe_hash=job.dedupe_hash, result=JUDGEMENT))
        db.add(LinkedInHelper(resume_id=resume_id, job_id=job_id, result=HELP))
        db.commit()
    fake_llm.reply_json(JUDGEMENT)
    text = "We build Python APIs with FastAPI and PostgreSQL. New grads welcome. " * 3
    item = auth_client.post(f"/api/linkedin/todo/{job_id}/description", json={"text": text})
    assert item.status_code == 200, item.text
    body = item.json()
    assert body["job"]["snippet_only"] is False and body["job"]["description"] == text.strip()
    assert body["provisional"] is False and body["score"] is not None
    assert body["match"]["llm_result"]["match_score"] == 90
    assert body["helper"] is None  # dropped, regenerated on demand
    with SessionLocal() as db:
        assert db.scalar(select(LLMCall.purpose)) == "match_judge"  # one fresh judge call


def test_answers_with_sponsorship_and_past_graduation():
    profile = CandidateProfile.model_validate(
        {**SAMPLE_PROFILE, "education": [{"school": "U", "grad_date": "2020-05"}]}
    )
    from app.schemas import DealBreakers

    rules = DealBreakers()
    rules.sponsorship.needs_sponsorship = True
    rules.location.locations = ["Seattle, WA"]
    job = Job(title="T", company_name="A", location="Boston, MA", remote=False)
    answers = {a.question: a.answer for a in easy_apply.fact_answers(profile, rules, job,
                                                                     utcnow().date())}  # fmt: skip
    assert answers["Will you now or in the future require visa sponsorship?"] == "Yes."
    assert answers["When can you start?"] == "Within 2 weeks of an offer."
    assert answers["Are you willing to relocate to Boston, MA?"].startswith("Yes, I'm open")
