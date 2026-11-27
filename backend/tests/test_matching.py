"""The Matcher end to end in Celery eager mode, with fake embedder, reranker and LLM."""

import json
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.agents.organizer import apply_fields, dedupe_hash
from app.db import SessionLocal, utcnow
from app.llm import adapter
from app.models import AgentRun, Feedback, Job, LLMCall, Match, Resume, User
from app.preferences import get_or_create
from app.profile import CandidateProfile, profile_text
from app.schemas import ScoreWeights
from tests.fakes import text_vector
from tests.files import SAMPLE_PROFILE

PY_STACK = "Build APIs in Python with FastAPI and PostgreSQL, shipped with Docker."
JOBS = {
    # title: (description, employment_type)
    "Backend Engineer, New Grad": (PY_STACK, "Full-time"),
    "Software Engineer II": ("2+ years of experience. Python, TypeScript, Docker.", None),
    "Staff Software Engineer": (PY_STACK, "Full-time"),
    "Software Engineer": ("5+ years of professional experience in Python.", "Full-time"),
    "Data Engineer": ("Python and SQL pipelines with Airflow and PostgreSQL.", "Full-time"),
    "Software Engineering Intern": (PY_STACK, "Intern"),
    "Marketing Manager": ("Brand campaigns and social media.", "Full-time"),
}
HIDDEN = {"Staff Software Engineer", "Software Engineer", "Software Engineering Intern"}
LLM_SCORES = {
    "Backend Engineer, New Grad": 100,
    "Software Engineer II": 70,
    "Data Engineer": 65,
    "Marketing Manager": 10,
}


class JudgeLLM:
    """litellm.completion stand-in that answers each job with a fixed judgement."""

    def __init__(self) -> None:
        self.titles: list[str] = []
        self.system_prompts: set[str] = set()

    def __call__(self, model: str, messages: list[dict], **kwargs):
        self.system_prompts.add(messages[0]["content"])
        title = messages[1]["content"].split("\n", 1)[0].removeprefix("Title: ")
        self.titles.append(title)
        score = LLM_SCORES[title]
        reply = {
            "match_score": score,
            "recommendation": "strong" if score >= 75 else "possible" if score >= 55 else "skip",
            "level_fit": "stretch" if "II" in title else "good",
            "matched_skills": ["Python"],
            "missing_skills": [],
            "sponsorship": "unknown",
            "reasons": ["Uses Python", "Fits the level"],
            "ai_pick": title == "Data Engineer",
        }
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(reply)))],
            usage=SimpleNamespace(prompt_tokens=100, completion_tokens=50),
        )


@pytest.fixture
def judge_llm(monkeypatch) -> JudgeLLM:
    fake = JudgeLLM()
    monkeypatch.setattr(adapter.litellm, "completion", fake)
    monkeypatch.setattr(adapter, "_cost_usd", lambda *a: 0.0)
    return fake


@pytest.fixture
def setup() -> dict[str, int]:
    """An active parsed resume and the labelled jobs. Returns {title: job_id}.

    The weights lean on the AI score, because the fake reranker's scores are low.
    """
    profile = CandidateProfile.model_validate(SAMPLE_PROFILE)
    with SessionLocal() as db:
        user = db.scalar(select(User))
        row = get_or_create(db, user.id)
        row.weights = ScoreWeights(ai=0.7, retrieval=0.1, freshness=0.1, taste=0.1).model_dump()
        db.add(
            Resume(
                user_id=user.id, version=1, filename="r.pdf", file_path="r.pdf",
                content_type="application/pdf", status="parsed", parsed_profile=SAMPLE_PROFILE,
                overrides={}, embedding=text_vector(profile_text(profile)), is_active=True,
            )
        )  # fmt: skip
        ids = {}
        for i, (title, (description, kind)) in enumerate(JOBS.items()):
            job = Job(
                source="greenhouse", external_id=str(i), company_name=f"Company {i}",
                title=title, location="Seattle, WA", employment_type=kind,
                description=description, posted_at=utcnow(),
                dedupe_hash=dedupe_hash(f"Company {i}", title, "Seattle"),
            )  # fmt: skip
            db.add(job)
            db.flush()
            ids[title] = job.id
        db.commit()
    return ids


def run_now(client) -> dict:
    assert client.post("/api/runs", json={}).status_code == 202
    return client.get("/api/runs").json()[0]  # eager mode: already finished


def matches_by_title() -> dict[str, Match]:
    with SessionLocal() as db:
        rows = db.execute(select(Match, Job).join(Job, Job.id == Match.job_id)).all()
        return {job.title: match for match, job in rows}


# ---------- the full run ----------


def test_match_run_end_to_end(auth_client, setup, judge_llm):
    run = run_now(auth_client)
    assert run["status"] == "succeeded", run["error"]
    assert run["stats"]["funnel"] == {
        "embedded": 7,
        "fetched": 7,
        "passed_filters": 4,
        "hidden": 3,
        "retrieved": 4,
        "reranked": 4,
        "judged": 4,
        "llm_calls": 4,
        "judge_skipped_budget": 0,
        "strong": 1,
        "possible": 2,
    }
    assert len(judge_llm.system_prompts) == 1  # stable, cacheable prefix

    with SessionLocal() as db:
        agents = {a.agent: a for a in db.scalars(select(AgentRun).where(AgentRun.run_id == 1))}
        assert set(agents) == {
            "job_resolver", "job_embedder", "matcher.filters", "matcher.retrieval",
            "matcher.rerank",
            "matcher.judge", "matcher.score", "notifier",
        }  # fmt: skip
        assert all(a.status == "succeeded" for a in agents.values())
        assert db.scalars(select(Job.embedding)).all().count(None) == 0

    m = matches_by_title()
    for title in HIDDEN:
        assert m[title].label == "hidden" and m[title].filter_reason
        assert m[title].final_score is None and m[title].llm_result is None
    assert m["Backend Engineer, New Grad"].label == "strong"
    assert m["Software Engineer II"].is_stretch
    assert m["Data Engineer"].is_ai_pick
    assert m["Marketing Manager"].label == "low"
    assert m["Backend Engineer, New Grad"].final_score > m["Marketing Manager"].final_score


def test_jobs_outside_the_top_k_stay_unranked(auth_client, setup, judge_llm, monkeypatch):
    from app.agents.matcher import pipeline

    monkeypatch.setattr(pipeline, "DEFAULT_TOP_K", 2)  # 4 jobs pass the filters, 2 are ranked
    run = run_now(auth_client)
    assert run["status"] == "succeeded", run["error"]
    assert run["stats"]["funnel"]["retrieved"] == 2
    labels = [m.label for m in matches_by_title().values()]
    assert labels.count(None) == 2


def test_judge_results_are_cached_per_resume_version(auth_client, setup, judge_llm):
    run_now(auth_client)
    assert len(judge_llm.titles) == 4
    second = run_now(auth_client)
    assert second["stats"]["funnel"]["llm_calls"] == 0
    assert second["stats"]["funnel"]["judged"] == 4  # all from the cache
    assert len(judge_llm.titles) == 4


def test_spend_cap_skips_judging_but_keeps_scores(auth_client, setup, judge_llm):
    with SessionLocal() as db:  # this month's spend already at the $1 budget (conftest)
        db.add(LLMCall(purpose="x", model="m", provider="p", cost_usd=1.0, success=True))
        db.commit()
    run = run_now(auth_client)
    assert run["status"] == "succeeded"
    funnel = run["stats"]["funnel"]
    assert (funnel["judged"], funnel["judge_skipped_budget"]) == (0, 4)
    assert judge_llm.titles == []
    m = matches_by_title()
    ranked = [m[t] for t in LLM_SCORES]
    assert all(r.llm_result is None and r.final_score is not None for r in ranked)


def test_changed_job_is_re_embedded():
    job = Job(title="SWE", company_name="X", description="old", embedding=[0.1] * 384)
    apply_fields(job, {"description": "new"})
    assert job.embedding is None
    job.embedding = [0.1] * 384
    apply_fields(job, {"salary_min": 100})  # not part of the embedded text
    assert job.embedding is not None


def test_no_resume_skips_matching(auth_client, judge_llm):
    run = run_now(auth_client)
    assert run["status"] == "succeeded"
    assert run["stats"]["funnel"]["skipped"] == "no parsed resume yet"


# ---------- feed API ----------


def feed(client, **params) -> dict:
    r = client.get("/api/feed", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def titles(page: dict) -> list[str]:
    return [item["job"]["title"] for item in page["items"]]


def test_feed_is_sorted_and_filterable(auth_client, setup, judge_llm):
    run_now(auth_client)
    page = feed(auth_client)
    assert page["total"] == 4
    assert titles(page)[0] == "Backend Engineer, New Grad"
    assert titles(page)[-1] == "Marketing Manager"
    scores = [i["match"]["final_score"] for i in page["items"]]
    assert scores == sorted(scores, reverse=True)
    assert page["items"][0]["match"]["llm_result"]["reasons"]

    assert titles(feed(auth_client, label="strong")) == ["Backend Engineer, New Grad"]
    assert titles(feed(auth_client, flag="stretch")) == ["Software Engineer II"]
    assert titles(feed(auth_client, flag="ai_pick")) == ["Data Engineer"]
    assert feed(auth_client, page_size=2, page=2)["items"][0]["job"]["title"] in JOBS

    hidden = feed(auth_client, show_hidden=True, label="hidden")
    assert set(titles(hidden)) == HIDDEN
    reasons = {i["job"]["title"]: i["match"]["filter_reason"] for i in hidden["items"]}
    assert "senior title" in reasons["Staff Software Engineer"]
    assert "job type internship" in reasons["Software Engineering Intern"]


def test_feed_item_for_job_detail(auth_client, setup, judge_llm):
    run_now(auth_client)
    top = feed(auth_client)["items"][0]
    item = auth_client.get(f"/api/feed/{top['job']['id']}").json()
    assert item["job"]["title"] == top["job"]["title"]
    assert item["match"]["final_score"] == top["match"]["final_score"]
    assert auth_client.get("/api/feed/999999").status_code == 404


def test_feed_needs_login_and_a_resume(client, auth_client):
    assert feed(auth_client)["total"] == 0  # no resume yet
    auth_client.cookies.clear()
    assert client.get("/api/feed").status_code == 401


def test_job_status_hides_and_saves(auth_client, setup, judge_llm):
    run_now(auth_client)
    top = setup["Backend Engineer, New Grad"]
    r = auth_client.put(f"/api/jobs/{top}/status", json={"status": "hidden"})
    assert r.status_code == 200 and r.json()["status"] == "hidden"
    assert "Backend Engineer, New Grad" not in titles(feed(auth_client))
    assert "Backend Engineer, New Grad" in titles(feed(auth_client, show_hidden=True))

    auth_client.put(f"/api/jobs/{top}/status", json={"status": "saved", "notes": "apply Mon"})
    saved = feed(auth_client, status="saved")
    assert titles(saved) == ["Backend Engineer, New Grad"]
    assert saved["items"][0]["status"]["notes"] == "apply Mon"
    assert auth_client.delete(f"/api/jobs/{top}/status").status_code == 204
    assert feed(auth_client, status="saved")["total"] == 0
    assert auth_client.put("/api/jobs/999/status", json={"status": "saved"}).status_code == 404


def test_feedback_updates_taste_scores(auth_client, setup, judge_llm):
    run_now(auth_client)
    before = matches_by_title()
    data, marketing = setup["Data Engineer"], setup["Marketing Manager"]

    r = auth_client.post("/api/feedback", json={"job_id": data, "thumb": "up"})
    assert r.status_code == 200 and r.json()["reason"] is None
    liked = matches_by_title()
    assert liked["Data Engineer"].taste_score > before["Data Engineer"].taste_score

    r = auth_client.post(
        "/api/feedback",
        json={"job_id": marketing, "thumb": "down", "reason": "not_interested_field"},
    )
    assert r.json()["reason"] == "not_interested_field"
    after = matches_by_title()
    assert after["Marketing Manager"].taste_score < liked["Marketing Manager"].taste_score
    item = next(i for i in feed(auth_client)["items"] if i["job"]["id"] == data)
    assert item["feedback"]["thumb"] == "up"

    # A thumbs down without a reason counts as "other"; a new rating replaces the old one.
    r = auth_client.post("/api/feedback", json={"job_id": data, "thumb": "down"})
    assert r.json()["reason"] == "other"
    with SessionLocal() as db:
        assert db.query(Feedback).count() == 2
    assert auth_client.delete(f"/api/feedback/{data}").status_code == 204
    bad = auth_client.post("/api/feedback", json={"job_id": data, "thumb": "down", "reason": "x"})
    assert bad.status_code == 422


def test_settings_change_refilters_without_llm(auth_client, setup, judge_llm):
    run_now(auth_client)
    calls = len(judge_llm.titles)
    r = auth_client.patch(
        "/api/settings", json={"deal_breakers": {"exclusions": {"keywords": ["marketing"]}}}
    )
    assert r.status_code == 200
    assert len(judge_llm.titles) == calls
    m = matches_by_title()["Marketing Manager"]
    assert m.label == "hidden" and "excluded keyword 'marketing'" in m.filter_reason
    assert "Marketing Manager" not in titles(feed(auth_client))


def test_suggested_roles_after_three_liked_ai_picks(auth_client, setup, judge_llm):
    run_now(auth_client)
    picks = ["Data Engineer", "Software Engineer II", "Marketing Manager"]
    with SessionLocal() as db:
        for match in db.scalars(select(Match).where(Match.job_id.in_(setup[t] for t in picks))):
            match.is_ai_pick, match.explore_role = True, "Analytics Engineer"
            db.add(Feedback(job_id=match.job_id, thumb="up"))
        db.commit()
    r = auth_client.get("/api/feed/suggested-roles")
    assert r.json() == [{"role": "Analytics Engineer", "liked_ai_picks": 3}]
