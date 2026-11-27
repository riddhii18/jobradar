"""Workable collector: the public jobs widget API (no key needed).

GET https://apply.workable.com/api/v1/widget/accounts/{account}?details=true
-> {"name": "Hugging Face", "description": ..., "jobs": [{title, shortcode,
     employment_type ("Full-time"), telecommuting (remote), url, application_url,
     published_on ("2026-05-29"), city, state, country,
     locations: [{city, region, country, hidden}], description (HTML)}]}

Checked 2026-11-26: apply.workable.com/robots.txt disallows nothing. The newer
`/api/v3/accounts/{account}/jobs` endpoint the careers page uses is a paginated POST
(it answers 404 to GET); the widget API returns every job with its description in one GET,
so it's the politer choice.
"""

from typing import Any

from app.agents.sources.base import RawPosting, employment_type, validate_all
from app.http.polite_fetch import PoliteClient
from app.text import html_to_text

API = "https://apply.workable.com/api/v1/widget/accounts/{token}?details=true"


def _location(job: dict[str, Any]) -> str | None:
    places = [loc for loc in job.get("locations") or [] if not loc.get("hidden")]
    if not places:
        places = [{"city": job.get("city"), "region": job.get("state"),
                   "country": job.get("country")}]  # fmt: skip
    names = [", ".join(p for p in (x.get("city"), x.get("region"), x.get("country")) if p)
             for x in places]  # fmt: skip
    return " • ".join(n for n in dict.fromkeys(names) if n) or None


def to_posting(job: dict[str, Any], company_name: str) -> dict[str, Any]:
    return {
        "source": "workable",
        "external_id": str(job.get("shortcode", "")),
        "company_name": company_name,
        "title": job.get("title") or "",
        "location": _location(job),
        "remote": True if job.get("telecommuting") else None,
        "employment_type": employment_type(job.get("employment_type")),
        "description": html_to_text(job.get("description")),
        "apply_url": job.get("url") or job.get("shortlink"),
        "posted_at": job.get("published_on") or job.get("created_at"),
    }


def collect(
    client: PoliteClient, token: str, company_name: str, known: frozenset[str] = frozenset()
) -> list[RawPosting]:
    data = client.get_json(API.format(token=token))
    return validate_all((to_posting(j, company_name) for j in data.get("jobs", [])), "workable")


def verify(client: PoliteClient, token: str) -> str | None:
    data = client.get_json(API.format(token=token))
    return (data.get("name") or "") if isinstance(data, dict) and "jobs" in data else None
