"""Stage 1: deal-breakers. Plain rules, no models, so they run over every job cheaply.

Each rule has a strictness from Settings: "hard" hides the job, "soft" subtracts
SOFT_PENALTY points from its final score. Every decision keeps a human-readable reason,
so hidden jobs can be audited from the feed ("Show hidden").

Level: the resume's years of experience + a stretch allowance that depends on the mode.
Jobs asking for more than my experience but within the stretch are kept and flagged
Stretch; jobs asking for >= experience + stretch + 1 years, or with clearly senior titles
(Staff, Principal, Director, VP, Head of), are hidden.
"""

import re
from dataclasses import dataclass, field

from app.agents.organizer import normalize_company
from app.schemas import DealBreakers, MatchMode

SOFT_PENALTY = 10.0

# ---------- level ----------

SENIOR_TITLE = re.compile(
    r"\b(staff|principal|director|vp|svp|evp|vice president|head of|distinguished|fellow|"
    r"chief|cto|cio)\b",
    re.IGNORECASE,
)
# Titles that imply experience without saying it. Roman numerals are matched
# case-sensitively and as whole words, so "III" isn't read as "II" and "ii" inside a word
# never counts.
IMPLIED_YEARS: list[tuple[re.Pattern[str], float]] = [
    (re.compile(r"\b(senior|sr\.?|lead)(?=\W|$)", re.IGNORECASE), 5),
    (re.compile(r"\bIV\b"), 6),
    (re.compile(r"\bIII\b"), 4),
    (re.compile(r"\bII\b"), 2),
]
JUNIOR_TITLE = re.compile(
    r"\b(new grad|new graduate|graduate|entry[- ]level|junior|jr\.?|associate|early career)\b",
    re.IGNORECASE,
)

NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "twelve": 12, "fifteen": 15,
}  # fmt: skip
_NUM = r"(\d{1,2}|" + "|".join(NUMBER_WORDS) + r")"
# "5+ years", "3-5 years", "3 to 5 yrs", "five or more years", "minimum of 4 years"
YEARS = re.compile(
    _NUM + r"\s*(?:\+|plus)?\s*(?:(?:-|–|to)\s*" + _NUM + r"\s*)?(?:\+\s*)?"
    r"(?:or more\s+)?(?:years?|yrs?)\b",
    re.IGNORECASE,
)
# A years mention only counts as a requirement when it is about experience...
EXPERIENCE_CONTEXT = re.compile(r"experience|industry|professional|working|in (a|the) role", re.I)
# ...and not on a "nice to have" line.
OPTIONAL_LINE = re.compile(r"prefer|bonus|nice[- ]to[- ]have|\bplus\b|ideally", re.IGNORECASE)


def _number(text: str) -> float:
    return float(NUMBER_WORDS.get(text.lower(), text))


def required_years(description: str) -> float | None:
    """The years of experience a posting requires: the highest lower bound it mentions.

    "3-5 years of experience" -> 3. "5+ years (7+ preferred)" -> 5 (the preferred line is
    skipped). Numbers over 20 are ignored ("we've been around for 25 years").
    """
    found: list[float] = []
    for line in re.split(r"[\n•;]|(?<=\.)\s", description):
        if OPTIONAL_LINE.search(line):
            continue
        for m in YEARS.finditer(line):
            context = line[max(0, m.start() - 40) : m.end() + 60]
            if not EXPERIENCE_CONTEXT.search(context):
                continue
            low = _number(m.group(1))
            if low <= 20:
                found.append(low)
    return max(found) if found else None


def title_years(title: str) -> float | None:
    if JUNIOR_TITLE.search(title):
        return 0
    for pattern, years in IMPLIED_YEARS:
        if pattern.search(title):
            return years
    return None


def stretch_years(rules: DealBreakers, mode: MatchMode) -> float:
    """Focused turns stretch off; Explore allows one more year than the setting."""
    base = rules.level.stretch_years
    return {"focused": 0, "balanced": base, "explore": base + 1}[mode]


# ---------- job type, work mode, sponsorship ----------


def job_type(employment_type: str | None, title: str) -> str | None:
    """Normalise ATS strings ("Full-time", "FullTime", "Intern") to our JobType values."""
    text = f"{employment_type or ''} {title}".lower()
    if re.search(r"\bintern(ship)?\b|\bco-?op\b", text):
        return "internship"
    if re.search(r"contract|temporary|\btemp\b|freelance|fixed[- ]term", text):
        return "contract"
    if re.search(r"part[- ]?time", text):
        return "part_time"
    if re.search(r"full[- ]?time|permanent|regular", text):
        return "full_time"
    return None  # not stated: treat as allowed


def work_mode(location: str | None, remote: bool | None, title: str) -> str | None:
    text = f"{location or ''} {title}".lower()
    if "hybrid" in text:
        return "hybrid"
    if remote or "remote" in text:
        return "remote"
    return "onsite" if location else None


NO_SPONSORSHIP = re.compile(
    r"(?:\bno\b|\bnot\b|unable to|cannot|can ?not|won'?t|will not|do not|does not|n't)"
    r"\s+(?:\w+\s+){0,4}sponsor"
    r"|without\s+(?:the\s+)?(?:need\s+(?:for\s+)?)?(?:\w+\s+){0,3}sponsorship"
    r"|\bu\.?s\.? citizens?(?:hip)?\s+(?:only|is required|required)"
    r"|must be (?:a )?\bu\.?s\.? citizen",
    re.IGNORECASE,
)
OFFERS_SPONSORSHIP = re.compile(
    r"sponsorship\s+(?:is\s+)?available|will\s+sponsor|offers?\s+(?:visa\s+)?sponsorship"
    r"|sponsor(?:ship)?\s+(?:for\s+)?(?:an?\s+)?h-?1b",
    re.IGNORECASE,
)


def sponsorship(text: str) -> str:
    """'not_offered', 'offered' or 'unknown'. "No" phrases are checked first, because
    "we do not offer visa sponsorship" also contains "offer visa sponsorship"."""
    if NO_SPONSORSHIP.search(text):
        return "not_offered"
    if OFFERS_SPONSORSHIP.search(text):
        return "offered"
    return "unknown"


# ---------- putting it together ----------


@dataclass
class JobFacts:
    """The fields a filter needs (a plain object, so rules are easy to test)."""

    title: str
    company_name: str = ""
    description: str = ""
    location: str | None = None
    remote: bool | None = None
    employment_type: str | None = None


@dataclass
class FilterResult:
    hidden: bool = False
    hide_reasons: list[str] = field(default_factory=list)
    soft_reasons: list[str] = field(default_factory=list)
    penalty: float = 0.0
    stretch: bool = False

    @property
    def reason(self) -> str | None:
        parts = self.hide_reasons + [f"soft: {r}" for r in self.soft_reasons]
        return "; ".join(parts) or None


def _violate(result: FilterResult, strictness: str, reason: str) -> None:
    if strictness == "hard":
        result.hidden = True
        result.hide_reasons.append(reason)
    else:
        result.penalty += SOFT_PENALTY
        result.soft_reasons.append(reason)


def _word_in(word: str, text: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text, re.IGNORECASE) is not None


def check(job: JobFacts, rules: DealBreakers, mode: MatchMode, my_years: float) -> FilterResult:
    result = FilterResult()

    # Level
    strict = rules.level.strictness
    allowed = my_years + stretch_years(rules, mode)
    if m := SENIOR_TITLE.search(job.title):
        _violate(result, strict, f"senior title ({m.group(0)})")
    else:
        asked = max(
            (y for y in (required_years(job.description), title_years(job.title)) if y),
            default=0.0,
        )
        if asked >= allowed + 1:
            _violate(result, strict, f"asks {asked:g}+ years, I have {my_years:g}")
        elif asked > my_years:
            result.stretch = True

    # Job type
    kind = job_type(job.employment_type, job.title)
    if kind and kind not in rules.job_types.allowed:
        _violate(result, rules.job_types.strictness, f"job type {kind}")

    # Location and work mode
    loc = rules.location
    mode_ = work_mode(job.location, job.remote, job.title)
    if (
        mode_
        and not {"remote": loc.remote_ok, "hybrid": loc.hybrid_ok, "onsite": loc.onsite_ok}[mode_]
    ):
        _violate(result, loc.strictness, f"{mode_} work")
    elif loc.locations and mode_ != "remote" and job.location:
        cities = [place.split(",")[0].strip() for place in loc.locations]
        if not any(_word_in(city, job.location) for city in cities if city):
            _violate(result, loc.strictness, f"location {job.location}")

    # Visa sponsorship (only matters if I need it)
    sp = rules.sponsorship
    if sp.needs_sponsorship:
        status = sponsorship(job.description)
        if status == "not_offered":
            _violate(result, sp.strictness, "no visa sponsorship")
        elif status == "unknown" and not sp.keep_unspecified:
            _violate(result, sp.strictness, "sponsorship not mentioned")

    # Excluded companies and keywords
    ex = rules.exclusions
    company = normalize_company(job.company_name)
    if any(normalize_company(c) == company for c in ex.companies):
        _violate(result, ex.strictness, f"excluded company {job.company_name}")
    text = f"{job.title}\n{job.description}"
    for word in ex.keywords:
        if word.strip() and _word_in(word.strip(), text):
            _violate(result, ex.strictness, f"excluded keyword '{word.strip()}'")
            break

    return result
