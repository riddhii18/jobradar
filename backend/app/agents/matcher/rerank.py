"""Stage 3: cross-encoder reranker, then the split into rank slots and exploration slots.

A cross-encoder (`BAAI/bge-reranker-base`) reads the resume summary and the job text
together, which is more accurate than comparing two separate embeddings, but slower, so
it only sees the retrieval top-K (~200). The best ~50 go on to the LLM judge:
most by rank, a few as exploration picks (see `select_for_judging`).
"""

import math
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from app.agents.matcher.retrieval import Candidate
from app.schemas import MatchMode
from app.taxonomy import onet

RERANK_MODEL = "BAAI/bge-reranker-base"
JUDGE_SLOTS = 50
# (rank slots, exploration slots) per matching mode.
SLOTS_BY_MODE: dict[str, tuple[int, int]] = {
    "focused": (45, 5),
    "balanced": (40, 10),
    "explore": (30, 20),
}


@lru_cache
def _model() -> Any:
    from sentence_transformers import CrossEncoder  # heavy import (torch), so lazy

    return CrossEncoder(RERANK_MODEL, device="cpu", max_length=512)


def score_pairs(query: str, docs: list[str]) -> list[float]:
    """Relevance of each doc to the query, 0-100."""
    if not docs:
        return []
    raw = [float(x) for x in _model().predict([(query, d) for d in docs])]
    # Depending on the sentence-transformers version the model returns logits or
    # probabilities; squash logits so the score is always 0-1.
    if any(x < 0 or x > 1 for x in raw):
        raw = [1 / (1 + math.exp(-x)) for x in raw]
    return [100 * x for x in raw]


@dataclass
class Pick:
    candidate: Candidate
    explore: bool = False
    explore_role: str | None = None


def _role_words(role: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", role.lower())) - {"and", "of", "the", "engineer"}


def matches_role(title: str, role: str) -> bool:
    """'Data Engineer' matches 'Senior Data Engineer, Platform'. 'engineer' alone is too
    common to count, so the role's other words must all be in the title."""
    words = _role_words(role)
    return bool(words) and words <= set(re.findall(r"[a-z0-9]+", title.lower()))


def select_for_judging(
    ranked: list[Candidate],
    titles: dict[int, str],
    related_roles: list[str],
    mode: MatchMode,
) -> list[Pick]:
    """Top rank slots, then exploration, until the exploration slots are full:
    1. jobs whose title contains a related role from the resume profile ('Data Engineer'),
    2. jobs in the same O*NET occupation as a related role ('ETL Developer' for 'Data
       Warehouse Engineer': different words, same kind of job),
    3. the next band of ranks."""
    rank_n, explore_n = SLOTS_BY_MODE[mode]
    picks = [Pick(c) for c in ranked[:rank_n]]
    rest = ranked[rank_n:]
    chosen: set[int] = set()
    for matcher in (matches_role, onet.same_occupation):
        for cand in rest:
            if len(chosen) >= explore_n:
                break
            if cand.job_id in chosen:
                continue
            title = titles[cand.job_id]
            role = next((r for r in related_roles if matcher(title, r)), None)
            if role:
                picks.append(Pick(cand, explore=True, explore_role=role))
                chosen.add(cand.job_id)
    for cand in rest:
        if len(chosen) >= explore_n:
            break
        if cand.job_id not in chosen:
            picks.append(Pick(cand, explore=True))
            chosen.add(cand.job_id)
    return picks
