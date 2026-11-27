"""Matching eval (M9): how good is each pipeline stage at putting the jobs I want on top?

Labels say which jobs are relevant for the active resume: a JSONL file, one line per job,
    {"job_id": 123, "relevant": true}        or, graded,   {"job_id": 123, "grade": 2}
(grade 0 = not relevant ... 3 = perfect; `relevant: true` means grade 1), or my own 👍/👎
(`labels_from_feedback`: 👍 = 1, 👎 = 0).

The labelled jobs are ranked four ways, by the score each stage leaves on the match row:
    retrieval (hybrid score only) → rerank (+ cross-encoder) → llm (AI score) → final.
For each: precision@k (share of the top k that is relevant) and nDCG@k (like precision,
but rewards relevant jobs near the very top and uses the grades). Jobs a stage didn't
score (outside its top-K) rank last. Results are saved in `eval_runs`.

Caveat for feedback labels: I only rate jobs the feed showed me, so they're already the
top of the final ranking; the eval compares stages on those, it can't see missed jobs.
"""

import json
import math
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import EvalRun, Feedback, Match, Resume

STAGES = ("retrieval", "rerank", "llm", "final")
DEFAULT_K = 10


def precision_at_k(ranked: list[int], grades: dict[int, float], k: int = DEFAULT_K) -> float:
    top = ranked[:k]
    return sum(1 for j in top if grades.get(j, 0) > 0) / len(top) if top else 0.0


def dcg(gains: list[float]) -> float:
    return sum((2**g - 1) / math.log2(i + 2) for i, g in enumerate(gains))


def ndcg_at_k(ranked: list[int], grades: dict[int, float], k: int = DEFAULT_K) -> float:
    """DCG of this ranking's top k divided by the best possible DCG (0 if nothing relevant)."""
    ideal = dcg(sorted(grades.values(), reverse=True)[:k])
    return dcg([grades.get(j, 0) for j in ranked[:k]]) / ideal if ideal > 0 else 0.0


def rank(job_ids: list[int], scores: dict[int, float]) -> list[int]:
    """Best score first; unscored jobs last; ties by job id (stable, repeatable)."""
    return sorted(job_ids, key=lambda j: (j not in scores, -scores.get(j, 0.0), j))


def evaluate(
    scores: dict[str, dict[int, float]], grades: dict[int, float], k: int = DEFAULT_K
) -> dict[str, dict[str, float]]:
    """{stage: {job_id: score}} → {stage: {precision, ndcg, scored}}."""
    ids = list(grades)
    out = {}
    for stage, by_job in scores.items():
        ranked = rank(ids, by_job)
        out[stage] = {
            "precision": round(precision_at_k(ranked, grades, k), 4),
            "ndcg": round(ndcg_at_k(ranked, grades, k), 4),
            "scored": sum(1 for j in ids if j in by_job),
        }
    return out


# ---------- labels ----------


def parse_label(row: dict) -> tuple[int, float]:
    if "grade" in row:
        return int(row["job_id"]), float(row["grade"])
    return int(row["job_id"]), 1.0 if row.get("relevant") else 0.0


def load_labels(path: Path) -> dict[int, float]:
    grades = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            job_id, grade = parse_label(json.loads(line))
            grades[job_id] = grade
    return grades


def labels_from_feedback(db: Session) -> dict[int, float]:
    return {fb.job_id: 1.0 if fb.thumb == "up" else 0.0 for fb in db.scalars(select(Feedback))}


def export_feedback(db: Session, path: Path) -> int:
    """Write my 👍/👎 as an eval labels file (to keep, edit or grade). Returns the count."""
    lines = [
        json.dumps({"job_id": job_id, "relevant": grade > 0})
        for job_id, grade in sorted(labels_from_feedback(db).items())
    ]
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return len(lines)


# ---------- scores from the database ----------


def active_resume_id(db: Session) -> int | None:
    return db.scalar(select(Resume.id).where(Resume.is_active, Resume.status == "parsed"))


def stage_scores(db: Session, resume_id: int, job_ids: list[int]) -> dict[str, dict[int, float]]:
    rows = db.scalars(
        select(Match).where(Match.resume_id == resume_id, Match.job_id.in_(job_ids))
    ).all()
    out: dict[str, dict[int, float]] = {stage: {} for stage in STAGES}
    for m in rows:
        ai = (m.llm_result or {}).get("match_score")
        for stage, value in (
            ("retrieval", m.retrieval_score),
            ("rerank", m.rerank_score),
            ("llm", ai),
            ("final", m.final_score),
        ):
            if value is not None:
                out[stage][m.job_id] = float(value)
    return out


def run_eval(
    db: Session, grades: dict[int, float], source: str, k: int = DEFAULT_K, save: bool = True
) -> EvalRun | None:
    """Evaluate the active resume's matches against `grades`; None without labels/resume."""
    resume_id = active_resume_id(db)
    if resume_id is None or not grades:
        return None
    metrics = evaluate(stage_scores(db, resume_id, list(grades)), grades, k)
    row = EvalRun(
        resume_id=resume_id,
        source=source[:100],
        n_labels=len(grades),
        n_relevant=sum(1 for g in grades.values() if g > 0),
        k=k,
        metrics=metrics,
    )
    if save:
        db.add(row)
        db.commit()
    return row
