"""Stage 2: hybrid retrieval. Cheap scores for every job that passed the filters; keep top-K.

hybrid = 0.35 * keyword rank   (Postgres full-text on jobs.search_vector: exact terms)
       + 0.45 * cosine         (pgvector: resume embedding vs job embedding: meaning)
       + 0.20 * skill overlap  (profile skills found in the job text, with synonyms)

Keyword rank is divided by the best rank among the candidates, so all three parts are on
a 0-1 scale. On SQLite (tests) the keyword rank and cosine are computed in Python.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

import numpy as np
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.agents.job_embedder import job_text
from app.models import Job
from app.profile import CandidateProfile
from app.taxonomy.skills import normalize_skill, skills_in_text

KEYWORD_W, SEMANTIC_W, SKILL_W = 0.35, 0.45, 0.20
DEFAULT_TOP_K = 200
MAX_SKILLS_FOR_OVERLAP = 8  # matching 8 of my skills already counts as a full overlap


@dataclass
class Candidate:
    """A job that passed the filters, with the scores collected so far (0-100)."""

    job_id: int
    skill_overlap: float = 0.0  # 0-1
    matched_skills: list[str] = field(default_factory=list)
    keyword: float = 0.0  # 0-1
    semantic: float = 0.0  # 0-1
    retrieval: float = 0.0  # 0-100
    rerank: float | None = None  # 0-100


def profile_skills(profile: CandidateProfile) -> set[str]:
    names = [s for group in profile.skills.values() for s in group]
    names += [s for exp in profile.experiences for s in exp.skills]
    return {normalize_skill(s) for s in names if s.strip()}


def skill_overlap(skills: set[str], text_: str) -> tuple[float, list[str]]:
    found = skills_in_text(skills, text_)
    if not skills:
        return 0.0, []
    return min(1.0, len(found) / min(len(skills), MAX_SKILLS_FOR_OVERLAP)), sorted(found)


def query_terms(profile: CandidateProfile) -> list[str]:
    """What the keyword search looks for: my target roles and skills."""
    terms = [*profile.target_roles, *profile_skills(profile)]
    return list(dict.fromkeys(t.lower() for t in terms if t.strip()))


def websearch_query(terms: Iterable[str]) -> str:
    """Postgres websearch syntax: '"backend engineer" or python or fastapi'."""
    return " or ".join(f'"{t}"' if " " in t else t for t in terms)


def _tokens(text_: str) -> set[str]:
    return set(re.findall(r"[a-z0-9+#.]+", text_.lower()))


def keyword_score_py(terms: list[str], title: str, body: str) -> float:
    """SQLite stand-in for ts_rank: title hits count double, like weight A vs B."""
    if not terms:
        return 0.0
    title_t, body_t = _tokens(title), _tokens(body)
    score = 0.0
    for term in terms:
        words = _tokens(term)
        if words and words <= title_t:
            score += 2
        elif words and words <= body_t:
            score += 1
    return score / (2 * len(terms))


def cosine(a, b) -> float:
    """Embeddings are normalised, so cosine is a dot product."""
    if a is None or b is None:
        return 0.0
    return float(np.dot(np.asarray(a, dtype=float), np.asarray(b, dtype=float)))


def _scores_postgres(
    db: Session, ids: list[int], terms: list[str], resume_vec
) -> dict[int, tuple[float, float]]:
    rows = db.execute(
        text(
            "SELECT id, ts_rank(search_vector, websearch_to_tsquery('english', :q), 32), "
            "CASE WHEN embedding IS NULL THEN 0 "
            "ELSE 1 - (embedding <=> CAST(:v AS vector)) END "
            "FROM jobs WHERE id = ANY(:ids)"
        ),
        {
            "q": websearch_query(terms),
            "v": "[" + ",".join(str(float(x)) for x in resume_vec) + "]",
            "ids": ids,
        },
    )
    return {row[0]: (float(row[1] or 0), float(row[2] or 0)) for row in rows}


def _scores_python(
    db: Session, ids: list[int], terms: list[str], resume_vec
) -> dict[int, tuple[float, float]]:
    out: dict[int, tuple[float, float]] = {}
    for start in range(0, len(ids), 1000):
        for job in db.scalars(select(Job).where(Job.id.in_(ids[start : start + 1000]))):
            kw = keyword_score_py(terms, job.title, job_text(job))
            out[job.id] = (kw, cosine(job.embedding, resume_vec))
    return out


def retrieve(
    db: Session,
    candidates: dict[int, Candidate],
    profile: CandidateProfile,
    resume_vec,
    top_k: int = DEFAULT_TOP_K,
) -> list[Candidate]:
    """Score every candidate (sets keyword, semantic, retrieval) and return the top-K."""
    if not candidates:
        return []
    ids = list(candidates)
    terms = query_terms(profile)
    if db.get_bind().dialect.name == "postgresql":
        raw = _scores_postgres(db, ids, terms, resume_vec)
    else:
        raw = _scores_python(db, ids, terms, resume_vec)
    best_kw = max((kw for kw, _ in raw.values()), default=0.0) or 1.0
    for job_id, cand in candidates.items():
        kw, sem = raw.get(job_id, (0.0, 0.0))
        cand.keyword = kw / best_kw
        cand.semantic = max(0.0, sem)
        cand.retrieval = 100 * (
            KEYWORD_W * cand.keyword + SEMANTIC_W * cand.semantic + SKILL_W * cand.skill_overlap
        )
    ranked = sorted(candidates.values(), key=lambda c: (-c.retrieval, c.job_id))
    return ranked[:top_k]
