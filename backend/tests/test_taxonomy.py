"""O*NET extract: skill aliases merged under the hand-made synonyms, title -> occupation."""

import pytest

from app.agents.matcher.rerank import select_for_judging
from app.agents.matcher.retrieval import Candidate
from app.taxonomy import onet
from app.taxonomy.skills import SYNONYMS, merge, normalize_skill, skills_in_text


def test_extract_carries_attribution():
    text = onet.attribution()
    assert "O*NET" in text and "CC BY 4.0" in text and "USDOL/ETA" in text
    assert len(onet.occupations()) >= 30


@pytest.mark.parametrize(
    "raw,canonical",
    [
        ("Amazon Web Services", "aws"),  # O*NET spelling joins the hand-made "aws"
        ("K8s", "kubernetes"),  # hand-made only
        ("Structured Query Language", "sql"),
        ("Oracle Java", "java"),
        ("Atlassian JIRA", "jira"),  # O*NET only
        ("Microsoft Power BI", "power bi"),
        ("Underwater Basket Weaving", "underwater basket weaving"),  # unknown: as is
    ],
)
def test_normalize_skill_uses_both_layers(raw, canonical):
    assert normalize_skill(raw) == canonical


def test_hand_made_synonyms_win_conflicts():
    merged = merge({"postgresql": ["postgres"]}, {"postgres db": ["postgres"], "redis": []})
    assert merged == {"postgresql": ["postgres", "postgres db"], "redis": []}
    assert set(SYNONYMS) <= set(merge(SYNONYMS, onet.tech_skills()))


def test_skills_in_text_finds_onet_spellings():
    assert skills_in_text(
        {"aws", "jira"}, "Experience with Amazon Web Services and Atlassian JIRA"
    ) == {
        "aws",
        "jira",
    }
    # "excel" alone is never a skill spelling ("excel at communication").
    assert skills_in_text({"microsoft excel"}, "You excel at communication") == set()


@pytest.mark.parametrize(
    "title,occupation",
    [
        ("Senior Backend Engineer II", "Software Developers"),
        ("Software Engineer, New Grad 2027", "Software Developers"),
        ("Data Scientist - Ads", "Data Scientists"),
        ("ETL Developer", "Data Warehousing Specialists"),
        ("Frontend Developer (React)", "Web Developers"),
        ("Information Security Engineer", "Information Security Engineers"),
        ("Database Administrator", "Database Administrators"),
        ("Account Executive, Enterprise", None),
    ],
)
def test_occupation_for_title(title, occupation):
    found = onet.occupation_for_title(title)
    assert (found.title if found else None) == occupation


def test_exploration_order(monkeypatch):
    from app.agents.matcher import rerank

    monkeypatch.setitem(rerank.SLOTS_BY_MODE, "balanced", (1, 3))
    ranked = [Candidate(job_id=i) for i in range(1, 6)]
    titles = {1: "Software Engineer", 2: "Recruiter", 3: "ETL Developer",
              4: "Data Warehouse Engineer", 5: "Office Manager"}  # fmt: skip
    picks = select_for_judging(ranked, titles, ["Data Warehouse Engineer"], "balanced")
    explore = [(p.candidate.job_id, p.explore_role) for p in picks if p.explore]
    assert explore == [
        (4, "Data Warehouse Engineer"),  # 1. title contains the related role
        (3, "Data Warehouse Engineer"),  # 2. same occupation (Data Warehousing Specialists)
        (2, None),  # 3. next band of ranks
    ]
