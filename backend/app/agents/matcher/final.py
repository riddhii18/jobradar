"""Stage 5: the final score and the label shown in the feed.

final = w_ai * AI score + w_retrieval * rerank (or retrieval) + w_fresh * freshness
        + w_taste * taste - soft deal-breaker penalties

Weights come from Settings (default 0.5 / 0.3 / 0.1 / 0.1). When a part is missing (the
LLM didn't judge the job, or it has no embedding for taste), the remaining weights are
renormalised to add up to 1, so a job isn't punished for a missing score.
"""

from datetime import datetime

from app.db import ensure_utc, utcnow
from app.schemas import ScoreWeights

STRONG, POSSIBLE = 75.0, 55.0
FRESH_DAYS, STALE_DAYS = 3, 30


def freshness(posted: datetime | None, now: datetime | None = None) -> float:
    """100 for jobs up to 3 days old, falling linearly to 0 at 30 days."""
    if posted is None:
        return 50.0
    now = now or utcnow()
    age = (now - ensure_utc(posted)).total_seconds() / 86400
    if age <= FRESH_DAYS:
        return 100.0
    return max(0.0, 100.0 * (STALE_DAYS - age) / (STALE_DAYS - FRESH_DAYS))


def final_score(
    weights: ScoreWeights,
    *,
    ai: float | None,
    retrieval: float | None,
    freshness_: float | None,
    taste: float | None,
    penalty: float = 0.0,
) -> float | None:
    parts = [
        (weights.ai, ai),
        (weights.retrieval, retrieval),
        (weights.freshness, freshness_),
        (weights.taste, taste),
    ]
    present = [(w, s) for w, s in parts if s is not None and w > 0]
    total_w = sum(w for w, _ in present)
    if total_w == 0:
        return None
    blended = sum(w * s for w, s in present) / total_w
    return round(max(0.0, min(100.0, blended - penalty)), 1)


def label(score: float | None, hidden: bool) -> str | None:
    if hidden:
        return "hidden"
    if score is None:
        return None
    if score >= STRONG:
        return "strong"
    return "possible" if score >= POSSIBLE else "low"
