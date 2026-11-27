"""Taste profile: what my 👍/👎 ratings say I like, as a 0-100 score per job.

- Likes: embeddings of liked jobs, clustered into up to 3 interest centroids with a small
  k-means (k grows with the number of likes), each rating weighted by recency
  (half-life HALF_LIFE_DAYS). A job is compared with its closest centroid.
- Cold start: with no likes, the centroid is the resume embedding. Until COLD_START_LIKES
  ratings exist, centroids are blended with the resume embedding.
- Dislikes: only "not_interested_field" builds the dislike centroid. The other reasons
  adjust their own rule instead of the map: "company" penalises that company,
  "location" that city, "too_senior" Stretch jobs. "other" is only recorded.
- Small boosts: liked companies and liked work modes (remote/hybrid/onsite).

score = 100 * (closeness to likes - 0.5 * closeness to dislikes) + boosts, clamped 0-100.
"""

import math
from dataclasses import dataclass, field
from datetime import datetime

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.matcher.filters import work_mode
from app.agents.organizer import normalize_city, normalize_company
from app.db import ensure_utc, utcnow
from app.models import Feedback, Job

HALF_LIFE_DAYS = 30
COLD_START_LIKES = 20
MAX_CLUSTERS = 3
DISLIKE_WEIGHT = 0.5
COMPANY_POINTS, COMPANY_CAP = 5.0, 15.0
WORK_MODE_POINTS, WORK_MODE_CAP = 2.0, 10.0
LOCATION_POINTS, LOCATION_CAP = 5.0, 15.0
TOO_SENIOR_POINTS, TOO_SENIOR_CAP = 5.0, 15.0


@dataclass
class Rating:
    vector: np.ndarray | None
    thumb: str  # up | down
    reason: str | None
    created_at: datetime
    company: str = ""
    city: str = ""
    work_mode: str | None = None


@dataclass
class TasteProfile:
    centroids: list[np.ndarray]
    dislike: np.ndarray | None = None
    companies: dict[str, float] = field(default_factory=dict)
    cities: dict[str, float] = field(default_factory=dict)
    work_modes: dict[str, float] = field(default_factory=dict)
    too_senior: int = 0
    likes: int = 0


def decay(created_at: datetime, now: datetime) -> float:
    age_days = max(0.0, (now - ensure_utc(created_at)).total_seconds() / 86400)
    return 0.5 ** (age_days / HALF_LIFE_DAYS)


def _unit(v: np.ndarray) -> np.ndarray:
    norm = np.linalg.norm(v)
    return v / norm if norm else v


def clusters_for(count: int) -> int:
    """1 cluster for a handful of likes, 2 from 6, 3 from 15."""
    if count >= 15:
        return 3
    return 2 if count >= 6 else 1


def kmeans(
    vectors: np.ndarray, weights: np.ndarray, k: int, iterations: int = 20
) -> list[np.ndarray]:
    """Weighted k-means on unit vectors (cosine). Deterministic: starts from the heaviest
    vector, then repeatedly the vector farthest from the chosen centres."""
    k = min(k, len(vectors))
    centres = [vectors[int(np.argmax(weights))]]
    while len(centres) < k:
        sims = np.max(vectors @ np.array(centres).T, axis=1)
        centres.append(vectors[int(np.argmin(sims))])
    centres_arr = np.array(centres)
    for _ in range(iterations):
        assign = np.argmax(vectors @ centres_arr.T, axis=1)
        new = []
        for i in range(k):
            members = assign == i
            if not members.any():
                new.append(centres_arr[i])
                continue
            new.append(_unit((vectors[members] * weights[members, None]).sum(axis=0)))
        new_arr = np.array(new)
        if np.allclose(new_arr, centres_arr):
            break
        centres_arr = new_arr
    return list(centres_arr)


def _bump(counter: dict[str, float], key: str, amount: float) -> None:
    if key:
        counter[key] = counter.get(key, 0.0) + amount


def build(ratings: list[Rating], resume_vec, now: datetime | None = None) -> TasteProfile:
    now = now or utcnow()
    resume = _unit(np.asarray(resume_vec, dtype=float))
    profile = TasteProfile(centroids=[resume])

    likes = [r for r in ratings if r.thumb == "up" and r.vector is not None]
    if likes:
        vecs = np.array([_unit(np.asarray(r.vector, dtype=float)) for r in likes])
        weights = np.array([decay(r.created_at, now) for r in likes])
        centres = kmeans(vecs, weights, clusters_for(len(likes)))
        trust = min(1.0, len(likes) / COLD_START_LIKES)  # ratings gradually take over
        profile.centroids = [_unit(trust * c + (1 - trust) * resume) for c in centres]
    profile.likes = len(likes)

    field_dislikes = [
        r
        for r in ratings
        if r.thumb == "down" and r.reason == "not_interested_field" and r.vector is not None
    ]
    if field_dislikes:
        total = sum(
            decay(r.created_at, now) * np.asarray(r.vector, dtype=float) for r in field_dislikes
        )
        profile.dislike = _unit(np.asarray(total, dtype=float))

    for r in ratings:
        w = decay(r.created_at, now)
        if r.thumb == "up":
            _bump(profile.companies, r.company, w)
            if r.work_mode:
                _bump(profile.work_modes, r.work_mode, w)
        elif r.reason == "company":
            _bump(profile.companies, r.company, -w)
        elif r.reason == "location":
            _bump(profile.cities, r.city, -w)
        elif r.reason == "too_senior":
            profile.too_senior += 1
    return profile


def _capped(points: float, cap: float) -> float:
    return max(-cap, min(cap, points))


def company_points(profile: TasteProfile, company: str) -> float:
    """The company boost: + for companies I liked, - for ones I disliked (capped)."""
    return _capped(COMPANY_POINTS * profile.companies.get(company, 0.0), COMPANY_CAP)


def score(
    profile: TasteProfile,
    job_vec,
    *,
    company: str = "",
    city: str = "",
    work_mode_: str | None = None,
    stretch: bool = False,
) -> float | None:
    """Taste score 0-100, or None if the job has no embedding yet."""
    if job_vec is None:
        return None
    v = _unit(np.asarray(job_vec, dtype=float))
    like = max(float(v @ c) for c in profile.centroids)
    dislike = float(v @ profile.dislike) if profile.dislike is not None else 0.0
    raw = 100 * (like - DISLIKE_WEIGHT * max(0.0, dislike))
    raw += company_points(profile, company)
    raw += _capped(LOCATION_POINTS * profile.cities.get(city, 0.0), LOCATION_CAP)
    if work_mode_:
        raw += _capped(WORK_MODE_POINTS * profile.work_modes.get(work_mode_, 0.0), WORK_MODE_CAP)
    if stretch:
        raw -= min(TOO_SENIOR_CAP, TOO_SENIOR_POINTS * profile.too_senior)
    return max(0.0, min(100.0, raw)) if math.isfinite(raw) else None


def job_keys(job: Job) -> dict[str, str | None]:
    """The counters' keys for a job: normalised company, city and work mode."""
    return {
        "company": normalize_company(job.company_name),
        "city": normalize_city(job.location),
        "work_mode_": work_mode(job.location, job.remote, job.title),
    }


def load(db: Session, resume_vec) -> TasteProfile:
    """Build the taste profile from the feedback table."""
    rows = db.execute(select(Feedback, Job).join(Job, Job.id == Feedback.job_id)).all()
    ratings = []
    for fb, job in rows:
        keys = job_keys(job)
        ratings.append(
            Rating(
                vector=None if job.embedding is None else np.asarray(job.embedding, dtype=float),
                thumb=fb.thumb,
                reason=fb.reason,
                created_at=fb.created_at,
                company=keys["company"] or "",
                city=keys["city"] or "",
                work_mode=keys["work_mode_"],
            )
        )
    return build(ratings, resume_vec)
