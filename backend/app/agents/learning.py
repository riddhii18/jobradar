"""Learned weights (M9): which signals actually predict my 👍, learned from my ratings.

1. Signals. When I rate a job, its signals are saved on the feedback row (`snapshot`):
   AI score, rerank score, the three retrieval parts (keyword, meaning, skills), taste
   score, freshness, company boost, remote and stretch flags. Saving them *before* the
   rating changes my taste profile keeps the model from seeing its own answer.
2. Model. A logistic regression predicts P(👍) from the standardised signals (z-scores,
   so coefficients are comparable). Written in numpy (gradient descent, L2 penalty), not
   scikit-learn: ~20 lines I can explain line by line, for ~10 features and a few hundred
   rows, and no 30 MB dependency in the API image.
3. Honest validation. Ratings are split by time: the oldest 75% train, the newest 25%
   validate (a random split would let the model peek at the future). Classes are balanced
   with sample weights, because I'll rate far more 👎 than 👍 (or the other way round).
4. Weights. The final score stays a weighted average of four 0-100 parts (AI, rerank,
   freshness, taste) so the labels Strong/Possible keep their meaning. A part's weight is
   its coefficient back on the raw scale (coef / std), negatives clipped to 0, normalised
   to sum to 1. The other signals only explain ("what matters to you").
5. Guard. The learned weights are accepted only if, on the validation ratings, ranking by
   the final score with them gives a higher AUC than with my hand-set weights. Either way
   the training is stored in `ranking_models` with the reason.

Retrained nightly (Beat) once RETRAIN_NEW_RATINGS new ratings exist, or by "Retrain now".
"""

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents.matcher import taste
from app.agents.matcher.final import final_score, freshness
from app.config import get_settings
from app.db import ensure_utc, utcnow
from app.models import Feedback, Job, Match, RankingModel, Resume, UserSettings
from app.schemas import ScoreWeights

FEATURES = (
    "ai",
    "rerank",
    "keyword",
    "meaning",
    "skills",
    "taste",
    "freshness",
    "company_boost",
    "remote",
    "stretch",
)
# Plain words for the "what matters to you" card.
PLAIN = {
    "ai": "a high AI judge score",
    "rerank": "a close resume match (reranker)",
    "keyword": "your keywords in the posting",
    "meaning": "a posting similar in meaning to your resume",
    "skills": "many of your skills listed",
    "taste": "similarity to jobs you liked before",
    "freshness": "a recent posting",
    "company_boost": "a company you liked before",
    "remote": "remote work",
    "stretch": "a stretch role (asks for more experience)",
}
# Feature -> the ScoreWeights part it sets.
BLEND = {"ai": "ai", "rerank": "retrieval", "freshness": "freshness", "taste": "taste"}

VAL_SHARE = 0.25
L2 = 1.0
STEPS, LEARNING_RATE = 2000, 0.1


# ---------- signals ----------


def signals_for(match: Match, job: Job, profile: taste.TasteProfile | None) -> dict[str, Any]:
    """The learner's inputs for one job (None = missing), plus the soft-rule penalty the
    final score subtracts (needed to recompute the hand-weighted score)."""
    keys = taste.job_keys(job)
    boost = taste.company_points(profile, keys["company"] or "") if profile else 0.0
    return {
        "ai": (match.llm_result or {}).get("match_score"),
        "rerank": match.rerank_score,
        "keyword": match.keyword_score,
        "meaning": match.semantic_score,
        "skills": match.skill_score,
        "taste": match.taste_score,
        "freshness": freshness(job.posted_at or job.first_seen_at),
        "company_boost": boost,
        "remote": 1.0 if keys["work_mode_"] == "remote" else 0.0,
        "stretch": 1.0 if match.is_stretch else 0.0,
        "penalty": match.filter_penalty or 0.0,
    }


def _active_resume(db: Session, user_id: int) -> Resume | None:
    return db.scalar(
        select(Resume).where(Resume.user_id == user_id, Resume.is_active, Resume.status == "parsed")
    )


def snapshot(db: Session, user_id: int, job: Job) -> dict[str, Any] | None:
    """Signals of `job` right now, for the feedback row (None if it was never matched)."""
    resume = _active_resume(db, user_id)
    if resume is None:
        return None
    match = db.scalar(select(Match).where(Match.resume_id == resume.id, Match.job_id == job.id))
    if match is None:
        return None
    profile = taste.load(db, resume.embedding) if resume.embedding is not None else None
    return signals_for(match, job, profile)


@dataclass
class Example:
    at: datetime
    signals: dict[str, Any]
    liked: bool


def load_examples(db: Session, user_id: int) -> list[Example]:
    """Every rating with signals, oldest first. Ratings from before M9 have no snapshot:
    their current match row stands in (slightly optimistic: taste already saw them)."""
    resume = _active_resume(db, user_id)
    rows = db.execute(select(Feedback, Job).join(Job, Job.id == Feedback.job_id)).all()
    matches: dict[int, Match] = {}
    if resume is not None:
        missing = [fb.job_id for fb, _ in rows if not fb.signals]
        if missing:
            query = select(Match).where(Match.resume_id == resume.id, Match.job_id.in_(missing))
            matches = {m.job_id: m for m in db.scalars(query)}
    out = []
    for fb, job in rows:
        signals = fb.signals
        if not signals and fb.job_id in matches:
            signals = signals_for(matches[fb.job_id], job, None)
        if signals:
            out.append(Example(ensure_utc(fb.created_at), signals, fb.thumb == "up"))
    out.sort(key=lambda e: e.at)
    return out


# ---------- the model (numpy) ----------


def matrix(examples: list[Example]) -> np.ndarray:
    """Rows = ratings, columns = FEATURES; a missing signal is NaN."""
    return np.array(
        [
            [np.nan if e.signals.get(f) is None else float(e.signals[f]) for f in FEATURES]
            for e in examples
        ],
        dtype=float,
    ).reshape(len(examples), len(FEATURES))


def standardiser(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Column means and standard deviations, ignoring missing values (constant → std 1)."""
    means = np.array([np.nanmean(c) if np.isfinite(c).any() else 0.0 for c in x.T])
    stds = np.array([np.nanstd(c) if np.isfinite(c).any() else 0.0 for c in x.T])
    stds[stds < 1e-9] = 1.0
    return means, stds


def standardise(x: np.ndarray, means: np.ndarray, stds: np.ndarray) -> np.ndarray:
    """z-scores; a missing value becomes 0, i.e. the training average."""
    z = (x - means) / stds
    return np.nan_to_num(z, nan=0.0)


def balanced_weights(y: np.ndarray) -> np.ndarray:
    """Each class counts as half the data, however many ratings it has."""
    n, pos = len(y), int(y.sum())
    return np.where(y == 1, n / (2 * pos), n / (2 * (n - pos)))


def sigmoid(t: np.ndarray) -> np.ndarray:
    return 1 / (1 + np.exp(-np.clip(t, -30, 30)))


def fit_logistic(
    z: np.ndarray, y: np.ndarray, sample_weight: np.ndarray, l2: float = L2
) -> tuple[np.ndarray, float]:
    """Weighted logistic regression by full-batch gradient descent.

    Loss = weighted mean log-loss + l2 / (2n) * |coef|^2 (the intercept isn't penalised).
    Convex, so plain gradient descent finds the same answer as a library solver.
    """
    n, d = z.shape
    coef, intercept = np.zeros(d), 0.0
    sw = sample_weight / sample_weight.sum()
    for _ in range(STEPS):
        error = (sigmoid(z @ coef + intercept) - y) * sw  # d(loss)/d(logit), per row
        coef -= LEARNING_RATE * (z.T @ error + l2 / n * coef)
        intercept -= LEARNING_RATE * error.sum()
    return coef, intercept


def auc(scores: list[float] | np.ndarray, labels: list[bool] | np.ndarray) -> float | None:
    """Chance that a random 👍 job scores higher than a random 👎 one (ties count half).
    None when one class is missing."""
    s, y = np.asarray(scores, dtype=float), np.asarray(labels, dtype=bool)
    pos, neg = s[y], s[~y]
    if len(pos) == 0 or len(neg) == 0:
        return None
    wins = (pos[:, None] > neg[None, :]).sum() + 0.5 * (pos[:, None] == neg[None, :]).sum()
    return float(wins / (len(pos) * len(neg)))


def weights_from(coef: np.ndarray, stds: np.ndarray) -> ScoreWeights | None:
    """Blend weights from the coefficients of the four final-score parts: back to the raw
    0-100 scale (coef / std), negatives clipped to 0, normalised to sum to 1."""
    raw = {BLEND[f]: max(0.0, coef[i] / stds[i]) for i, f in enumerate(FEATURES) if f in BLEND}
    total = sum(raw.values())
    if total <= 0:
        return None
    parts = {k: round(v / total, 3) for k, v in raw.items()}
    biggest = max(parts, key=parts.get)  # put the rounding error on the biggest part
    parts[biggest] = round(1 - sum(v for k, v in parts.items() if k != biggest), 3)
    return ScoreWeights(**parts)


def blended(examples: list[Example], weights: ScoreWeights) -> list[float]:
    """What the final score would be with these weights (unscorable → 0)."""
    out = []
    for e in examples:
        s = e.signals
        score = final_score(
            weights,
            ai=s.get("ai"),
            retrieval=s.get("rerank"),
            freshness_=s.get("freshness"),
            taste=s.get("taste"),
            penalty=s.get("penalty") or 0.0,
        )
        out.append(score if score is not None else 0.0)
    return out


# ---------- training ----------


@dataclass
class TrainResult:
    status: str  # trained | not_enough | one_class
    reason: str
    n_ratings: int
    model: RankingModel | None = None


def _hand_weights(row: UserSettings) -> ScoreWeights:
    return ScoreWeights.model_validate(row.weights)


def train(db: Session, user_id: int, now: datetime | None = None) -> TrainResult:
    """Fit on all ratings and store the model (accepted or not). Commits."""
    from app.preferences import get_or_create

    cfg = get_settings()
    now = now or utcnow()
    examples = load_examples(db, user_id)
    n = len(examples)
    if n < cfg.learn_min_ratings:
        need = cfg.learn_min_ratings - n
        return TrainResult("not_enough", f"{n} ratings so far; {need} more needed", n)

    n_val = max(2, math.ceil(n * VAL_SHARE))
    train_ex, val_ex = examples[:-n_val], examples[-n_val:]
    y_train = np.array([e.liked for e in train_ex], dtype=float)
    y_val = [e.liked for e in val_ex]
    if not (2 <= y_train.sum() <= len(y_train) - 2) or len(set(y_val)) < 2:
        reason = "need both 👍 and 👎 among the older and the newest ratings"
        return TrainResult("one_class", reason, n)

    x_train = matrix(train_ex)
    means, stds = standardiser(x_train)
    coef, intercept = fit_logistic(
        standardise(x_train, means, stds), y_train, balanced_weights(y_train)
    )

    model_auc = auc(sigmoid(standardise(matrix(val_ex), means, stds) @ coef + intercept), y_val)
    hand = _hand_weights(get_or_create(db, user_id))
    hand_auc = auc(blended(val_ex, hand), y_val)
    learned = weights_from(coef, stds)
    learned_auc = auc(blended(val_ex, learned), y_val) if learned else None
    if learned is None:
        accepted, reason = False, "no final-score part predicted 👍; kept the hand weights"
    elif learned_auc is not None and hand_auc is not None and learned_auc > hand_auc:
        accepted = True
        reason = f"validation AUC {learned_auc:.3f} beats the hand weights' {hand_auc:.3f}"
    else:
        accepted = False
        reason = (
            f"validation AUC {learned_auc:.3f} doesn't beat the hand weights' "
            f"{hand_auc:.3f}; kept the hand weights"
        )

    model = RankingModel(
        user_id=user_id,
        n_ratings=n,
        n_train=len(train_ex),
        n_val=len(val_ex),
        features=list(FEATURES),
        coefficients=[round(float(c), 4) for c in coef],
        intercept=round(float(intercept), 4),
        means=[round(float(m), 4) for m in means],
        stds=[round(float(s), 4) for s in stds],
        metrics={
            "model_auc": model_auc,
            "hand_auc": hand_auc,
            "learned_weights_auc": learned_auc,
            "train_likes": int(y_train.sum()),
            "val_likes": int(sum(y_val)),
        },
        hand_weights=hand.model_dump(),
        learned_weights=learned.model_dump() if learned else None,
        accepted=accepted,
        reason=reason,
        trained_at=now,
    )
    db.add(model)
    db.commit()
    return TrainResult("trained", reason, n, model)


def latest(db: Session, user_id: int) -> RankingModel | None:
    return db.scalar(
        select(RankingModel)
        .where(RankingModel.user_id == user_id)
        .order_by(RankingModel.trained_at.desc(), RankingModel.id.desc())
        .limit(1)
    )


def active_weights(db: Session, row: UserSettings) -> tuple[ScoreWeights, str]:
    """The weights the final score uses and where they come from ("hand" | "learned"):
    learned only when switched on and the latest training was accepted."""
    if row.use_learned_weights:
        model = latest(db, row.user_id)
        if model is not None and model.accepted and model.learned_weights:
            return ScoreWeights.model_validate(model.learned_weights), "learned"
    return _hand_weights(row), "hand"


def new_ratings_since(db: Session, model: RankingModel | None) -> int:
    query = select(func.count(Feedback.id))
    if model is not None:
        query = query.where(Feedback.created_at > model.trained_at)
    return db.scalar(query) or 0


def retrain_due(db: Session, user_id: int) -> bool:
    """Nightly: retrain once RETRAIN_NEW_RATINGS ratings arrived since the last model."""
    model = latest(db, user_id)
    if model is None:
        return new_ratings_since(db, None) >= get_settings().learn_min_ratings
    return new_ratings_since(db, model) >= get_settings().learn_retrain_new_ratings


def explain(model: RankingModel, top: int = 3) -> list[dict[str, Any]]:
    """The strongest standardised coefficients in plain words, biggest first."""
    pairs = sorted(zip(model.features, model.coefficients, strict=True), key=lambda p: -abs(p[1]))
    out = []
    for name, c in pairs:
        if abs(c) < 0.05:
            continue
        direction = "up" if c > 0 else "down"
        if sum(1 for o in out if o["direction"] == direction) >= top:
            continue
        verb = "makes a 👍 more likely" if c > 0 else "makes a 👍 less likely"
        text = f"{PLAIN.get(name, name)[0].upper()}{PLAIN.get(name, name)[1:]} {verb}"
        out.append({"feature": name, "coefficient": c, "direction": direction, "text": text})
    return out
