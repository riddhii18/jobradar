"""Lever collector: the public Postings API (no key needed).

GET https://api.lever.co/v0/postings/{company}?mode=json
-> [{id, text (title), categories: {location, commitment, team}, workplaceType,
     description (HTML), lists: [{text, content (HTML)}], additional (HTML),
     hostedUrl, createdAt (ms since epoch), salaryRange?: {min, max, currency, interval}}]
"""

from datetime import UTC, datetime
from typing import Any

from app.agents.sources.base import RawPosting, employment_type, mentions_remote, validate_all
from app.http.polite_fetch import PoliteClient
from app.text import html_to_text

API = "https://api.lever.co/v0/postings/{token}?mode=json"


def _description(job: dict[str, Any]) -> str:
    parts = [html_to_text(job.get("description"))]
    for section in job.get("lists") or []:
        parts.append(f"{section.get('text', '')}\n{html_to_text(section.get('content'))}")
    parts.append(html_to_text(job.get("additional")))
    return "\n\n".join(p.strip() for p in parts if p and p.strip())


def _remote(job: dict[str, Any], location: str | None) -> bool | None:
    workplace = job.get("workplaceType")
    if workplace == "remote":
        return True
    if workplace in ("onsite", "hybrid"):
        return False
    return mentions_remote(location)


def _int(value: Any) -> int | None:
    return int(value) if isinstance(value, int | float) else None


def to_posting(job: dict[str, Any], company_name: str) -> dict[str, Any]:
    categories = job.get("categories") or {}
    location = categories.get("location")
    salary = job.get("salaryRange") or {}
    yearly = salary.get("interval") == "per-year-salary"  # skip hourly/monthly ranges
    created = job.get("createdAt")
    return {
        "source": "lever",
        "external_id": str(job.get("id", "")),
        "company_name": company_name,
        "title": job.get("text") or "",
        "location": location,
        "remote": _remote(job, location),
        "employment_type": employment_type(categories.get("commitment")),
        "salary_min": _int(salary.get("min")) if yearly else None,
        "salary_max": _int(salary.get("max")) if yearly else None,
        "salary_currency": salary.get("currency") if yearly else None,
        "description": _description(job),
        "apply_url": job.get("hostedUrl") or job.get("applyUrl"),
        "posted_at": datetime.fromtimestamp(created / 1000, UTC) if created else None,
    }


def collect(
    client: PoliteClient, token: str, company_name: str, known: frozenset[str] = frozenset()
) -> list[RawPosting]:
    data = client.get_json(API.format(token=token))
    if not isinstance(data, list):  # unknown boards answer {"ok": false, ...}
        raise ValueError(f"unexpected Lever response for {token!r}")
    return validate_all((to_posting(j, company_name) for j in data), "lever")


def verify(client: PoliteClient, token: str) -> str | None:
    """One small call (limit=1). Lever's API has no company name, so the name is ""."""
    data = client.get_json(f"https://api.lever.co/v0/postings/{token}?mode=json&limit=1")
    return "" if isinstance(data, list) else None
