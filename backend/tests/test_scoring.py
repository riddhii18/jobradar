"""Pure scoring pieces: skill synonyms, retrieval helpers, exploration split, taste, final."""

from datetime import timedelta

import numpy as np
import pytest

from app.agents.matcher import taste
from app.agents.matcher.final import final_score, freshness, label
from app.agents.matcher.rerank import SLOTS_BY_MODE, matches_role, select_for_judging
from app.agents.matcher.retrieval import Candidate, keyword_score_py, skill_overlap
from app.db import utcnow
from app.schemas import ScoreWeights
from app.taxonomy.skills import normalize_skill, skills_in_text

# ---------- skills ----------


def test_skill_synonyms():
    assert normalize_skill("K8s") == "kubernetes"
    assert normalize_skill(" Postgres ") == "postgresql"
    assert normalize_skill("Some Niche Tool") == "some niche tool"


def test_skills_in_text_respects_symbols_and_synonyms():
    skills = {"kubernetes", "postgresql", "c++", "c#", "node.js", "java"}
    text = "Deploy on k8s with Postgres. C++ a plus. Node.js services. JavaScript frontend."
    assert skills_in_text(skills, text) == {"kubernetes", "postgresql", "c++", "node.js"}


def test_skill_overlap_is_capped():
    overlap, matched = skill_overlap({"python", "fastapi"}, "Python and FastAPI")
    assert overlap == 1.0 and matched == ["fastapi", "python"]
    assert skill_overlap(set(), "Python")[0] == 0.0


def test_keyword_score_weighs_title_double():
    terms = ["backend engineer", "python"]
    in_title = keyword_score_py(terms, "Backend Engineer", "We use Python")
    in_body = keyword_score_py(terms, "Engineer", "backend engineer, python")
    assert in_title > in_body > 0


# ---------- exploration split ----------


def candidates(n: int) -> list[Candidate]:
    return [Candidate(job_id=i, rerank=100 - i * 0.5) for i in range(n)]


@pytest.mark.parametrize("mode", ["focused", "balanced", "explore"])
def test_exploration_split_by_mode(mode):
    ranked = candidates(120)
    titles = {c.job_id: "Software Engineer" for c in ranked}
    picks = select_for_judging(ranked, titles, ["Data Engineer"], mode)
    rank_n, explore_n = SLOTS_BY_MODE[mode]
    assert len(picks) == rank_n + explore_n == 50
    assert [p.candidate.job_id for p in picks[:rank_n]] == list(range(rank_n))
    assert sum(p.explore for p in picks) == explore_n


def test_exploration_prefers_related_roles_then_next_band():
    ranked = candidates(100)
    titles = {c.job_id: "Software Engineer" for c in ranked}
    titles[90] = "Senior Data Engineer, Platform"
    titles[95] = "Data Engineer"
    picks = select_for_judging(ranked, titles, ["Data Engineer"], "balanced")
    explore = [p for p in picks if p.explore]
    assert [p.candidate.job_id for p in explore[:2]] == [90, 95]
    assert explore[0].explore_role == "Data Engineer"
    assert [p.candidate.job_id for p in explore[2:]] == list(range(40, 48))  # next band
    assert all(p.explore_role is None for p in explore[2:])


def test_role_match_needs_more_than_engineer():
    assert matches_role("Data Engineer II", "Data Engineer")
    assert not matches_role("Software Engineer", "Data Engineer")
    assert not matches_role("Anything", "Engineer")


# ---------- taste profile (synthetic vectors) ----------

E = np.eye(4)
RESUME = E[0]


def near(axis: int, jitter: float = 0.05, seed: int = 0) -> np.ndarray:
    v = E[axis] + jitter * np.random.default_rng(seed).normal(size=4)
    return v / np.linalg.norm(v)


def rating(vec, thumb="up", reason=None, days_ago=0, **kw) -> taste.Rating:
    return taste.Rating(
        vector=np.asarray(vec), thumb=thumb, reason=reason,
        created_at=utcnow() - timedelta(days=days_ago), **kw,
    )  # fmt: skip


def test_cold_start_uses_the_resume():
    profile = taste.build([], RESUME)
    assert len(profile.centroids) == 1 and np.allclose(profile.centroids[0], RESUME)
    assert taste.score(profile, RESUME) == pytest.approx(100)
    assert taste.score(profile, E[1]) == pytest.approx(0)
    assert taste.score(profile, None) is None


def test_likes_pull_scores_up():
    cold = taste.build([], RESUME)
    warm = taste.build([rating(near(1, seed=i)) for i in range(20)], RESUME)
    assert taste.score(warm, E[1]) > taste.score(cold, E[1]) + 50


def test_few_likes_blend_with_the_resume():
    profile = taste.build([rating(E[1])], RESUME)  # 1 of 20: mostly still the resume
    assert taste.score(profile, RESUME) > taste.score(profile, E[1]) > 0


def test_two_interests_get_two_centroids():
    likes = [rating(near(1, seed=i)) for i in range(10)] + [
        rating(near(2, seed=100 + i)) for i in range(10)
    ]
    profile = taste.build(likes, RESUME)
    assert len(profile.centroids) == 3  # 20 likes -> k = 3
    assert taste.score(profile, E[1]) > 90 and taste.score(profile, E[2]) > 90


def test_clusters_grow_with_likes():
    assert [taste.clusters_for(n) for n in (1, 5, 6, 14, 15, 100)] == [1, 1, 2, 2, 3, 3]


def test_field_dislikes_push_down():
    likes = [rating(near(1, seed=i)) for i in range(20)]
    job = taste._unit(E[1] + E[3])  # half liked area, half disliked
    base = taste.score(taste.build(likes, RESUME), job)
    disliked = likes + [rating(E[3], thumb="down", reason="not_interested_field")]
    assert taste.score(taste.build(disliked, RESUME), job) < base


def test_other_dislike_reasons_do_not_touch_the_centroid():
    likes = [rating(near(1, seed=i)) for i in range(20)]
    others = [
        rating(E[3], thumb="down", reason="company", company="acme"),
        rating(E[3], thumb="down", reason="location", city="austin"),
        rating(E[3], thumb="down", reason="too_senior"),
        rating(E[3], thumb="down", reason="other"),
    ]
    base, profile = taste.build(likes, RESUME), taste.build(likes + others, RESUME)
    assert profile.dislike is None
    assert all(np.allclose(a, b) for a, b in zip(base.centroids, profile.centroids, strict=True))
    job = taste._unit(E[1] + E[3])
    assert taste.score(profile, job) == pytest.approx(taste.score(base, job))
    # ...but each reason adjusts its own rule
    assert taste.score(profile, job, company="acme") < taste.score(base, job, company="acme")
    assert taste.score(profile, job, city="austin") < taste.score(base, job, city="austin")
    assert taste.score(profile, job, stretch=True) < taste.score(profile, job)


def test_recent_ratings_count_more():
    assert taste.decay(utcnow(), utcnow()) == pytest.approx(1)
    assert taste.decay(utcnow() - timedelta(days=30), utcnow()) == pytest.approx(0.5, abs=0.01)


def test_company_and_work_mode_boosts():
    likes = [rating(E[0], company="figma", work_mode="remote")]
    profile = taste.build(likes, RESUME)
    job = taste._unit(E[0] + E[1])
    plain = taste.score(profile, job)
    assert taste.score(profile, job, company="figma") > plain
    assert taste.score(profile, job, work_mode_="remote") > plain


# ---------- final score ----------

W = ScoreWeights()


def test_final_score_default_weights():
    score = final_score(W, ai=90, retrieval=80, freshness_=100, taste=60)
    assert score == pytest.approx(0.5 * 90 + 0.3 * 80 + 0.1 * 100 + 0.1 * 60)


def test_final_score_renormalises_without_ai():
    score = final_score(W, ai=None, retrieval=80, freshness_=100, taste=60)
    assert score == pytest.approx((0.3 * 80 + 0.1 * 100 + 0.1 * 60) / 0.5)  # = 80
    assert final_score(W, ai=None, retrieval=None, freshness_=None, taste=None) is None


def test_final_score_soft_penalty_and_clamp():
    assert final_score(W, ai=60, retrieval=60, freshness_=60, taste=60, penalty=10) == 50
    assert final_score(W, ai=5, retrieval=5, freshness_=5, taste=5, penalty=10) == 0


def test_custom_weights():
    weights = ScoreWeights(ai=0, retrieval=1, freshness=0, taste=0)
    assert final_score(weights, ai=10, retrieval=70, freshness_=0, taste=0) == 70


def test_labels():
    assert [label(s, False) for s in (75, 74.9, 55, 54.9, None)] == [
        "strong", "possible", "possible", "low", None,
    ]  # fmt: skip
    assert label(90, True) == "hidden"


def test_freshness():
    now = utcnow()
    assert freshness(now - timedelta(days=1), now) == 100
    assert freshness(now - timedelta(days=16.5), now) == pytest.approx(50)
    assert freshness(now - timedelta(days=60), now) == 0
    assert freshness(None, now) == 50
