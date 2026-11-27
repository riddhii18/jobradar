"""O*NET role knowledge: which occupation a job title belongs to, and software aliases.

Data: app/taxonomy/data/onet_tech.json, a ~120 KB extract built by
backend/scripts/build_taxonomy.py from the O*NET 31.0 Database by the U.S. Department of
Labor, Employment and Training Administration (USDOL/ETA), used under CC BY 4.0
(https://creativecommons.org/licenses/by/4.0/). We kept ~40 tech occupations and changed
the data (cleaned titles, derived skill aliases); see the file's "changes" field.

- `occupation_for_title("Sr. Backend Engineer II")` -> Software Developers (15-1252.00):
  seniority words and numbers are dropped, then the longest known title found in it wins.
- `same_occupation(a, b)`: do two titles name the same kind of job? The matcher uses it
  for exploration picks ("Platform Engineer" fits a related role "Infrastructure Engineer").
- `TECH_SKILLS`: canonical software name -> other spellings, merged into the skill
  synonyms (app/taxonomy/skills.py), where the hand-made dictionary wins any conflict.
"""

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).parent / "data" / "onet_tech.json"

NOISE = re.compile(
    r"\b(senior|sr|junior|jr|staff|principal|lead|intern|internship|new grad|graduate|"
    r"entry level|early career|associate|i{1,3}|iv|[0-9]+)\b"
)


# Common tech titles O*NET doesn't list (it predates some of them). Hand-made, and it wins
# over the O*NET titles, like the hand-made skill synonyms do.
HAND_TITLES = {
    "software developers": ["software engineer", "backend engineer", "back end engineer",
                            "backend developer", "platform engineer", "mobile engineer",
                            "ios engineer", "android engineer", "ios developer",
                            "android developer", "full stack engineer", "systems engineer"],
    "web developers": ["frontend engineer", "front end engineer", "frontend developer",
                       "front end developer", "ui engineer", "web engineer"],
    "web and digital interface designers": ["product designer", "ux designer", "ui designer",
                                            "ux ui designer", "interaction designer"],
    "data scientists": ["machine learning engineer", "ml engineer", "ai engineer",
                        "applied scientist", "data scientist"],
    "business intelligence analysts": ["data analyst", "analytics engineer", "bi analyst"],
    "software quality assurance analysts and testers": ["qa engineer", "test engineer", "sdet",
                                                        "quality engineer"],
    "computer and information research scientists": ["research scientist", "research engineer"],
    "computer systems engineers/architects": ["cloud engineer", "solutions architect",
                                              "cloud architect"],
}  # fmt: skip


@dataclass(frozen=True)
class Occupation:
    code: str
    title: str
    titles: tuple[str, ...]
    related: tuple[str, ...]
    skills: tuple[str, ...]


def clean(title: str) -> str:
    """'Sr. Software Engineer II, Payments (Remote)' -> 'software engineer'."""
    title = title.lower()
    title = re.split(r"\s[-–—|]\s|,|\(|/", title)[0]
    title = re.sub(r"[^a-z0-9+#. ]+", " ", title).replace(".", " ")
    return " ".join(NOISE.sub(" ", title).split())


@lru_cache
def _data() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))


@lru_cache
def occupations() -> dict[str, Occupation]:
    return {
        o["code"]: Occupation(
            o["code"], o["title"], tuple(o["titles"]), tuple(o["related"]), tuple(o["skills"])
        )
        for o in _data()["occupations"]
    }


@lru_cache
def _title_index() -> dict[str, str]:
    """cleaned title -> occupation code. Hand-made titles first, then the first occupation
    listing a title keeps it. Plural occupation names also count singular ("data scientist")."""
    by_name = {o.title.lower(): o.code for o in occupations().values()}
    index: dict[str, str] = {}
    for name, titles in HAND_TITLES.items():
        for title in titles:
            index[clean(title)] = by_name[name]
    for occ in occupations().values():
        for title in (occ.title, *occ.titles):
            key = clean(title)
            if key and len(key) > 2:
                index.setdefault(key, occ.code)
                if key.endswith("s") and not key.endswith("ss"):
                    index.setdefault(key[:-1], occ.code)
    return index


@lru_cache(maxsize=4096)
def occupation_for_title(title: str) -> Occupation | None:
    key = clean(title)
    if not key:
        return None
    index = _title_index()
    if key in index:
        return occupations()[index[key]]
    # Longest known title contained in this one, on word boundaries.
    padded = f" {key} "
    best = max(
        (t for t in index if len(t.split()) >= 2 and f" {t} " in padded),
        key=len,
        default=None,
    )
    return occupations()[index[best]] if best else None


def same_occupation(a: str, b: str) -> bool:
    oa, ob = occupation_for_title(a), occupation_for_title(b)
    return oa is not None and oa == ob


def related_occupations(title: str) -> list[Occupation]:
    occ = occupation_for_title(title)
    if occ is None:
        return []
    return [occupations()[c] for c in occ.related if c in occupations()]


@lru_cache
def tech_skills() -> dict[str, list[str]]:
    return dict(_data()["skills"])


def attribution() -> str:
    data = _data()
    return f"{data['source']} {data['license']}"
