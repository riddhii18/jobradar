"""Skill synonyms: different spellings of one skill map to one canonical name.

Two layers:
- `SYNONYMS`, a small hand-made dictionary ("k8s" = "kubernetes", "postgres" = "postgresql").
  It is the override: whatever it says wins.
- O*NET's software list for tech occupations (app/taxonomy/onet.py), e.g.
  "Amazon Web Services AWS software" -> aws / "amazon web services". Its spellings are
  added to the matching hand-made entry, or become new entries.
Ambiguous short aliases ("go", "r") are left out on purpose: "go" matches "go-to-market"
and "r" matches almost anything.
"""

import re
from functools import lru_cache

from app.taxonomy.onet import tech_skills

SYNONYMS: dict[str, list[str]] = {
    "python": ["python3", "py"],
    "javascript": ["js", "ecmascript", "es6"],
    "typescript": ["ts"],
    "golang": ["go lang"],
    "c++": ["cpp", "c plus plus"],
    "c#": ["csharp", "c sharp"],
    "java": [],
    "kotlin": [],
    "rust": [],
    "sql": [],
    "postgresql": ["postgres", "psql"],
    "mysql": [],
    "mongodb": ["mongo"],
    "redis": [],
    "react": ["react.js", "reactjs"],
    "node.js": ["node", "nodejs"],
    "next.js": ["nextjs"],
    "vue": ["vue.js", "vuejs"],
    "fastapi": [],
    "django": [],
    "flask": [],
    "spring": ["spring boot"],
    "aws": ["amazon web services"],
    "gcp": ["google cloud", "google cloud platform"],
    "azure": ["microsoft azure"],
    "docker": ["containers"],
    "kubernetes": ["k8s"],
    "terraform": [],
    "ci/cd": ["ci cd", "continuous integration"],
    "git": [],
    "linux": [],
    "rest": ["rest api", "restful"],
    "graphql": [],
    "kafka": ["apache kafka"],
    "spark": ["apache spark", "pyspark"],
    "airflow": ["apache airflow"],
    "machine learning": ["ml"],
    "deep learning": [],
    "pytorch": ["torch"],
    "tensorflow": [],
    "llm": ["llms", "large language models", "large language model"],
    "nlp": ["natural language processing"],
    "computer vision": ["cv"],
    "pandas": [],
    "numpy": [],
    "distributed systems": [],
    "microservices": ["micro-services"],
}


def merge(hand: dict[str, list[str]], extra: dict[str, list[str]]) -> dict[str, list[str]]:
    """Hand-made synonyms + taxonomy synonyms. A taxonomy entry that shares any spelling
    with a hand-made one joins it; spellings the hand-made dict already uses elsewhere are
    dropped, so the hand-made dict always decides."""
    merged = {canonical: list(aliases) for canonical, aliases in hand.items()}
    owner = {a: c for c, aliases in merged.items() for a in [c, *aliases]}
    for canonical, aliases in extra.items():
        spellings = [canonical, *aliases]
        target = next((owner[s] for s in spellings if s in owner), canonical)
        merged.setdefault(target, [])
        for s in spellings:
            if s not in owner:
                if s != target:
                    merged[target].append(s)
                owner[s] = target
    return merged


ALL_SYNONYMS = merge(SYNONYMS, tech_skills())

_ALIAS_TO_CANONICAL = {
    alias: canonical
    for canonical, aliases in ALL_SYNONYMS.items()
    for alias in [canonical, *aliases]
}


def normalize_skill(skill: str) -> str:
    """'K8s' -> 'kubernetes'. Unknown skills are just lower-cased and trimmed."""
    key = " ".join(skill.lower().split())
    return _ALIAS_TO_CANONICAL.get(key, key)


def spellings(canonical: str) -> list[str]:
    return [canonical, *ALL_SYNONYMS.get(canonical, [])]


@lru_cache(maxsize=2048)
def _pattern(spelling: str) -> re.Pattern[str]:
    # Word boundaries that also respect "+", "#" and "." so "c++" doesn't match "c" and
    # "node" doesn't match "node.js"'s neighbours.
    return re.compile(rf"(?<![\w+#]){re.escape(spelling)}(?![\w+#]|\.\w)", re.IGNORECASE)


def skills_in_text(skills: set[str], text: str) -> set[str]:
    """Which of these canonical skills the text mentions, under any spelling."""
    return {s for s in skills if any(_pattern(sp).search(text) for sp in spellings(s))}
