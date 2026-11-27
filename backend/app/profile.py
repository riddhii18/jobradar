"""CandidateProfile: what the Resume Reader agent extracts from the resume.

This is the LLM's output schema. Every LLM answer is validated against it, so the rest of the
app can trust the shape. Field descriptions end up in the JSON Schema shown to the model.
"""

from typing import Any, Literal

from pydantic import BaseModel, Field

Level = Literal["intern", "new_grad", "junior", "mid", "senior", "staff_plus"]

YEAR_MONTH = r"^\d{4}(-\d{2})?$"  # "2027" or "2027-05"


class Contact(BaseModel):
    name: str | None = None
    email: str | None = None
    phone: str | None = None
    location: str | None = Field(None, description="City, state/country as written")
    links: list[str] = Field(default_factory=list, description="GitHub, portfolio, LinkedIn")


class Education(BaseModel):
    school: str
    degree: str | None = Field(None, description="e.g. B.S., M.S.")
    field: str | None = Field(None, description="e.g. Computer Science")
    grad_date: str | None = Field(
        None, pattern=YEAR_MONTH, description="Graduation date (expected or past), YYYY-MM"
    )
    gpa: str | None = None


class Experience(BaseModel):
    title: str
    company: str
    start: str | None = Field(None, pattern=YEAR_MONTH, description="YYYY-MM")
    end: str | None = Field(None, pattern=YEAR_MONTH, description="YYYY-MM, null if current")
    location: str | None = None
    kind: Literal["full_time", "internship", "part_time", "contract", "research", "other"] = (
        "full_time"
    )
    highlights: list[str] = Field(default_factory=list, description="Key achievements, short")
    skills: list[str] = Field(default_factory=list, description="Skills used in this role")


class Project(BaseModel):
    name: str
    description: str | None = None
    skills: list[str] = Field(default_factory=list)
    url: str | None = None


class CandidateProfile(BaseModel):
    contact: Contact = Field(default_factory=Contact)
    education: list[Education] = Field(default_factory=list)
    experiences: list[Experience] = Field(default_factory=list)
    projects: list[Project] = Field(default_factory=list)
    skills: dict[str, list[str]] = Field(
        default_factory=dict,
        description="Skills grouped by category, e.g. {languages: [...], frameworks: [...]}",
    )
    total_years_experience: float = Field(
        ge=0,
        le=60,
        description=(
            "Years of relevant professional experience. Full-time counts fully; internships, "
            "part-time and research count about half; overlapping periods count once."
        ),
    )
    level: Level = Field(description="Inferred career level for job matching")
    target_roles: list[str] = Field(
        min_length=1, description="Job titles this person is clearly qualified for"
    )
    related_roles: list[str] = Field(
        default_factory=list,
        description="Adjacent titles they could plausibly do, beyond the obvious ones",
    )
    search_queries: list[str] = Field(
        default_factory=list, description="Short job-search queries, e.g. backend engineer python"
    )
    needs_sponsorship: bool | None = Field(
        None, description="Only if the resume states work authorization; otherwise null"
    )


def apply_overrides(parsed: dict[str, Any], overrides: dict[str, Any]) -> CandidateProfile:
    """The profile the app uses: the parsed one with the user's top-level corrections on top.

    Raises pydantic.ValidationError if the result is not a valid profile.
    """
    return CandidateProfile.model_validate({**parsed, **overrides})


def profile_text(profile: CandidateProfile) -> str:
    """A compact text version of the profile for embedding.

    The embedding model reads at most ~512 tokens, so this keeps the parts that matter for
    matching (roles, skills, experience) instead of the raw resume.
    """
    lines = [
        "Target roles: " + ", ".join(profile.target_roles),
        "Related roles: " + ", ".join(profile.related_roles),
        "Skills: " + ", ".join(s for group in profile.skills.values() for s in group),
    ]
    for exp in profile.experiences:
        lines.append(f"{exp.title} at {exp.company}: " + "; ".join(exp.highlights))
    for proj in profile.projects:
        lines.append(f"Project {proj.name}: {proj.description or ''} ({', '.join(proj.skills)})")
    return "\n".join(lines)
