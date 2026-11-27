"""M9: learned weights, the matching eval and the Insights API."""

import json
from datetime import timedelta

import numpy as np
import pytest
from sqlalchemy import select

from app.agents import learning
from app.db import SessionLocal, utcnow
from app.evaluation import (
    evaluate,
    export_feedback,
    load_labels,
    ndcg_at_k,
    precision_at_k,
    rank,
    run_eval,
)
from app.models import EvalRun, Feedback, Job, RankingModel, User
from app.preferences import get_or_create
from app.schemas import ScoreWeights
from tests.test_matching import judge_llm, matches_by_title, run_now, setup  # noqa: F401


def user_id() -> int:
    with SessionLocal() as db:
        return db.scalar(select(User.id))


def add_ratings(n: int, liked_if, seed: int = 0) -> None:
    """n rated jobs, one hour apart, with random signals; `liked_if(signals)` decides 👍."""
    rng = np.random.default_rng(seed)
    start = utcnow() - timedelta(hours=n + 1)
    with SessionLocal() as db:
        for i in range(n):
            job = Job(
                source="greenhouse", external_id=f"L{i}", company_name=f"Co {i}",
                title=f"Engineer {i}", dedupe_hash=f"h{i}", description="",
            )  # fmt: skip
            db.add(job)
            db.flush()
            signals = {f: float(rng.uniform(0, 100)) for f in ("ai", "rerank", "keyword")}
            signals |= {f: float(rng.uniform(0, 100)) for f in ("meaning", "skills", "taste")}
            signals |= {"freshness": float(rng.uniform(0, 100)), "company_boost": 0.0}
            signals |= {"remote": float(rng.integers(0, 2)), "stretch": 0.0, "penalty": 0.0}
            liked = liked_if(signals, rng)
            db.add(
                Feedback(
                    job_id=job.id, thumb="up" if liked else "down", signals=signals,
                    created_at=start + timedelta(hours=i),
                )
            )  # fmt: skip
        db.commit()


def set_hand_weights(**weights: float) -> None:
    with SessionLocal() as db:
        get_or_create(db, user_id()).weights = ScoreWeights(**weights).model_dump()
        db.commit()


# ---------- training ----------


def test_the_feature_that_drives_likes_dominates_the_learned_weights():
    add_ratings(120, lambda s, rng: s["taste"] + rng.normal(0, 10) > 50)
    with SessionLocal() as db:
        result = learning.train(db, user_id())
        model = result.model

    assert result.status == "trained"
    coefs = dict(zip(model.features, model.coefficients, strict=True))
    assert max(coefs, key=lambda f: abs(coefs[f])) == "taste"
    assert model.learned_weights["taste"] > 0.6
    assert sum(model.learned_weights.values()) == pytest.approx(1, abs=0.001)
    assert (model.n_train, model.n_val) == (90, 30)  # time split: the newest 25% validate
    # The default hand weights lean on the (here random) AI score, so learning wins.
    assert model.accepted, model.reason
    assert model.metrics["learned_weights_auc"] > model.metrics["hand_auc"]
    assert model.metrics["model_auc"] > 0.85
    assert learning.explain(model)[0]["feature"] == "taste"
    assert "Similarity to jobs you liked" in learning.explain(model)[0]["text"]


def test_auc_guard_keeps_hand_weights_that_are_already_best(auth_client):
    set_hand_weights(ai=1.0, retrieval=0.0, freshness=0.0, taste=0.0)
    add_ratings(80, lambda s, rng: s["ai"] > 60)  # the AI score alone decides: AUC 1.0
    with SessionLocal() as db:
        model = learning.train(db, user_id()).model
    assert not model.accepted
    assert "kept the hand weights" in model.reason
    assert model.metrics["hand_auc"] == 1.0

    # Even with "Use learned weights" on, a rejected model leaves the hand weights active.
    assert auth_client.patch("/api/settings", json={"use_learned_weights": True}).status_code == 200
    view = auth_client.get("/api/learning").json()
    assert view["use_learned_weights"] is True
    assert view["active"] == "hand"
    assert view["active_weights"]["ai"] == 1.0
    assert view["model"]["accepted"] is False


def test_not_enough_ratings_trains_nothing(auth_client):
    add_ratings(10, lambda s, rng: s["taste"] > 50)
    r = auth_client.post("/api/learning/retrain")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "not_enough"
    assert "40 more needed" in body["reason"]
    assert body["learning"]["model"] is None and body["learning"]["ratings"] == 10
    with SessionLocal() as db:
        assert db.query(RankingModel).count() == 0


def test_only_one_class_is_refused():
    add_ratings(60, lambda s, rng: True)
    with SessionLocal() as db:
        result = learning.train(db, user_id())
    assert result.status == "one_class" and result.model is None


def test_use_learned_weights_switches_the_active_weights(auth_client):
    add_ratings(120, lambda s, rng: s["taste"] + rng.normal(0, 10) > 50)
    body = auth_client.post("/api/learning/retrain").json()
    assert body["status"] == "trained"
    assert body["learning"]["active"] == "hand"  # off by default
    auth_client.patch("/api/settings", json={"use_learned_weights": True})
    view = auth_client.get("/api/learning").json()
    assert view["active"] == "learned"
    assert view["active_weights"] == view["learned_weights"]
    assert view["new_since_model"] == 0


def test_nightly_retrains_only_after_enough_new_ratings():
    from app.worker import learn

    add_ratings(120, lambda s, rng: s["taste"] > 50)
    with SessionLocal() as db:
        uid = user_id()
        get_or_create(db, uid)
        db.commit()
        assert learn(db, uid)["status"] == "trained"  # first time: 120 >= 50
        assert learn(db, uid)["status"] == "skipped"  # nothing new since
        assert db.query(RankingModel).count() == 1


def test_auc_and_weights_from_coefficients():
    assert learning.auc([3, 2, 1], [True, False, False]) == 1.0
    assert learning.auc([1, 1], [True, False]) == 0.5
    assert learning.auc([1, 2], [True, True]) is None
    coef = np.zeros(len(learning.FEATURES))
    assert learning.weights_from(coef, np.ones(len(coef))) is None
    coef[learning.FEATURES.index("ai")] = 2.0
    coef[learning.FEATURES.index("taste")] = -1.0  # negative → weight 0
    coef[learning.FEATURES.index("freshness")] = 1.0
    w = learning.weights_from(coef, np.ones(len(coef)))
    assert w == ScoreWeights(ai=0.667, retrieval=0.0, freshness=0.333, taste=0.0)


# ---------- signals saved with feedback ----------


def test_feedback_saves_the_signals_from_before_the_rating(auth_client, setup, judge_llm):  # noqa: F811
    run_now(auth_client)
    before = matches_by_title()["Data Engineer"]
    auth_client.post("/api/feedback", json={"job_id": setup["Data Engineer"], "thumb": "up"})
    with SessionLocal() as db:
        signals = db.scalar(select(Feedback.signals))
    assert signals["taste"] == before.taste_score  # not the score after the like
    assert signals["ai"] == before.llm_result["match_score"]
    assert signals["keyword"] == before.keyword_score is not None
    assert set(learning.FEATURES) <= signals.keys()


# ---------- eval ----------


def test_eval_metrics_on_toy_rankings():
    grades = {1: 1.0, 2: 0.0, 3: 1.0, 4: 0.0}
    assert precision_at_k([1, 2, 3, 4], grades, k=2) == 0.5
    assert precision_at_k([], grades) == 0.0
    assert ndcg_at_k([1, 3, 2, 4], grades, k=4) == 1.0  # both relevant on top
    assert ndcg_at_k([2, 4, 1, 3], grades, k=4) < ndcg_at_k([2, 1, 4, 3], grades, k=4)
    assert ndcg_at_k([1, 2], {1: 0.0, 2: 0.0}) == 0.0
    graded = {1: 3.0, 2: 1.0}
    assert ndcg_at_k([1, 2], graded) == 1.0 and ndcg_at_k([2, 1], graded) < 1.0
    assert rank([1, 2, 3], {2: 5.0, 3: 5.0}) == [2, 3, 1]  # unscored last, ties by id

    scores = {"retrieval": {2: 90, 4: 80, 1: 70}, "final": {1: 90, 3: 80, 2: 10}}
    result = evaluate(scores, grades, k=2)
    assert result["retrieval"]["precision"] == 0.0 and result["final"]["precision"] == 1.0
    assert result["final"]["ndcg"] == 1.0 and result["retrieval"]["scored"] == 3


def test_labels_file_and_feedback_export(tmp_path, auth_client, setup, judge_llm):  # noqa: F811
    path = tmp_path / "labels.jsonl"
    lines = [{"job_id": 1, "relevant": True}, {"job_id": 2, "grade": 2}, {"job_id": 3}]
    path.write_text("\n".join(json.dumps(x) for x in lines) + "\n\n")
    assert load_labels(path) == {1: 1.0, 2: 2.0, 3: 0.0}

    run_now(auth_client)
    auth_client.post("/api/feedback", json={"job_id": setup["Data Engineer"], "thumb": "up"})
    auth_client.post("/api/feedback", json={"job_id": setup["Marketing Manager"], "thumb": "down"})
    out = tmp_path / "mine.jsonl"
    with SessionLocal() as db:
        assert export_feedback(db, out) == 2
        grades = load_labels(out)
        assert grades[setup["Data Engineer"]] == 1.0
        row = run_eval(db, grades, "mine.jsonl", k=10)
    assert row is not None and row.n_labels == 2 and row.n_relevant == 1
    assert set(row.metrics) == {"retrieval", "rerank", "llm", "final"}
    with SessionLocal() as db:
        assert db.query(EvalRun).count() == 1


# ---------- Insights API ----------


def test_insights_dashboard(auth_client, setup, judge_llm):  # noqa: F811
    run_now(auth_client)
    auth_client.post("/api/feedback", json={"job_id": setup["Data Engineer"], "thumb": "up"})
    auth_client.post("/api/learning/retrain")  # not enough ratings, but runs the eval

    body = auth_client.get("/api/insights").json()
    run = body["runs"][-1]
    assert run["status"] == "succeeded" and run["duration_s"] is not None
    assert run["funnel"]["passed_filters"] >= run["funnel"]["retrieved"]
    assert body["eval"]["source"] == "feedback" and body["eval"]["n_labels"] == 1
    assert body["learning"]["active"] == "hand" and body["learning"]["min_ratings"] == 50
    assert body["spend"]["cap_usd"] == 1.0 and body["spend"]["calls"] > 0
    assert body["registry"]["total"] == 0  # the test jobs have no company boards

    assert auth_client.get("/api/insights", params={"runs": 0}).status_code == 422


def test_insights_needs_login(client):
    assert client.get("/api/insights").status_code == 401
    assert client.post("/api/learning/retrain").status_code == 401
