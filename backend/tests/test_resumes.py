import copy

import pytest
from pydantic import ValidationError

from app.db import SessionLocal
from app.models import Resume
from app.profile import CandidateProfile, apply_overrides
from tests.files import RESUME_LINES, SAMPLE_PROFILE, make_docx, make_pdf

PDF_TYPE = "application/pdf"


def upload(client, name: str, data: bytes):
    return client.post("/api/resumes", files={"file": (name, data, "application/octet-stream")})


# ---------- CandidateProfile schema ----------


def test_profile_schema_accepts_sample():
    profile = CandidateProfile.model_validate(SAMPLE_PROFILE)
    assert profile.level == "new_grad"
    assert profile.education[0].grad_date == "2027-05"


@pytest.mark.parametrize(
    "change",
    [
        {"level": "wizard"},
        {"total_years_experience": -1},
        {"target_roles": []},
        {"education": [{"school": "X", "grad_date": "May 2027"}]},
    ],
)
def test_profile_schema_rejects_bad_values(change):
    with pytest.raises(ValidationError):
        CandidateProfile.model_validate({**SAMPLE_PROFILE, **change})


def test_overrides_replace_top_level_fields():
    profile = apply_overrides(SAMPLE_PROFILE, {"level": "junior"})
    assert profile.level == "junior"
    assert profile.target_roles == SAMPLE_PROFILE["target_roles"]


# ---------- Upload and the Resume Reader agent ----------


def test_upload_pdf_parses_activates_and_prefills_settings(auth_client, fake_llm):
    fake_llm.reply_json(SAMPLE_PROFILE)
    r = upload(auth_client, "resume.pdf", make_pdf(RESUME_LINES))
    assert r.status_code == 202, r.text

    # Celery runs inline in tests, so parsing has already happened.
    resume = auth_client.get(f"/api/resumes/{r.json()['id']}").json()
    assert resume["status"] == "parsed", resume["error"]
    assert resume["is_active"] and resume["has_embedding"] and resume["version"] == 1
    assert resume["profile"]["target_roles"] == ["Software Engineer", "Backend Engineer"]
    assert auth_client.get("/api/resumes/active").json()["id"] == resume["id"]

    with SessionLocal() as db:
        stored = db.get(Resume, resume["id"])
        assert "FastAPI" in stored.text  # text came out of the PDF
        assert len(stored.embedding) == 384

    rules = auth_client.get("/api/settings").json()["deal_breakers"]
    assert rules["location"]["locations"] == ["Seattle, WA"]


def test_upload_docx(auth_client, fake_llm):
    fake_llm.reply_json(SAMPLE_PROFILE)
    r = upload(auth_client, "resume.docx", make_docx(RESUME_LINES))
    assert r.status_code == 202
    assert auth_client.get(f"/api/resumes/{r.json()['id']}").json()["status"] == "parsed"


def test_new_version_becomes_active(auth_client, fake_llm):
    fake_llm.reply_json(SAMPLE_PROFILE)
    first = upload(auth_client, "v1.pdf", make_pdf(RESUME_LINES)).json()
    fake_llm.reply_json({**SAMPLE_PROFILE, "level": "junior"})
    second = upload(auth_client, "v2.pdf", make_pdf(RESUME_LINES)).json()

    listing = auth_client.get("/api/resumes").json()
    assert [(r["version"], r["is_active"]) for r in listing] == [(2, True), (1, False)]

    # Switch back to version 1.
    assert auth_client.post(f"/api/resumes/{first['id']}/activate").json()["is_active"]
    assert auth_client.get("/api/resumes/active").json()["id"] == first["id"]
    assert not auth_client.get(f"/api/resumes/{second['id']}").json()["is_active"]


def test_llm_failure_marks_resume_failed_and_retry_works(auth_client, fake_llm):
    fake_llm.replies += [RuntimeError("quota"), RuntimeError("ollama down")]
    r = upload(auth_client, "resume.pdf", make_pdf(RESUME_LINES))
    resume = auth_client.get(f"/api/resumes/{r.json()['id']}").json()
    assert resume["status"] == "failed" and "quota" in resume["error"]
    assert not resume["is_active"]

    fake_llm.reply_json(SAMPLE_PROFILE)
    auth_client.post(f"/api/resumes/{resume['id']}/retry")
    assert auth_client.get(f"/api/resumes/{resume['id']}").json()["status"] == "parsed"


def test_retry_shows_the_resume_as_queued_again(auth_client, fake_llm, monkeypatch):
    from app import worker

    fake_llm.replies += [RuntimeError("quota"), RuntimeError("ollama down")]
    r = upload(auth_client, "resume.pdf", make_pdf(RESUME_LINES))
    monkeypatch.setattr(worker.parse_resume, "delay", lambda resume_id: None)  # stays queued
    retried = auth_client.post(f"/api/resumes/{r.json()['id']}/retry").json()
    assert retried["status"] == "queued" and retried["error"] is None


def test_pdf_without_text_fails_without_calling_llm(auth_client, fake_llm):
    r = upload(auth_client, "scan.pdf", make_pdf([]))
    resume = auth_client.get(f"/api/resumes/{r.json()['id']}").json()
    assert resume["status"] == "failed" and "no text" in resume["error"]
    assert fake_llm.calls == []


def test_rejects_wrong_type_fake_content_and_big_files(auth_client, monkeypatch):
    assert upload(auth_client, "resume.txt", b"hello").status_code == 415
    assert upload(auth_client, "resume.pdf", b"MZ not really a pdf").status_code == 400
    assert upload(auth_client, "resume.docx", make_pdf(RESUME_LINES)).status_code == 400

    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "max_upload_mb", 0)
    assert upload(auth_client, "resume.pdf", make_pdf(RESUME_LINES)).status_code == 413


def test_upload_requires_login(client):
    assert upload(client, "resume.pdf", make_pdf(RESUME_LINES)).status_code == 401


def test_overrides_are_validated_and_applied(auth_client, fake_llm):
    fake_llm.reply_json(copy.deepcopy(SAMPLE_PROFILE))
    rid = upload(auth_client, "resume.pdf", make_pdf(RESUME_LINES)).json()["id"]

    bad = auth_client.put(f"/api/resumes/{rid}/overrides", json={"overrides": {"level": "x"}})
    assert bad.status_code == 422

    roles = ["Platform Engineer"]
    r = auth_client.put(
        f"/api/resumes/{rid}/overrides", json={"overrides": {"target_roles": roles}}
    )
    assert r.status_code == 200
    body = r.json()
    assert body["profile"]["target_roles"] == roles
    assert body["parsed_profile"]["target_roles"] == SAMPLE_PROFILE["target_roles"]  # kept
