"""Greenhouse collector: the public Job Board API (no key needed).

GET https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true
-> {"jobs": [{id, title, location: {name}, content (escaped HTML), absolute_url,
              first_published, updated_at, ...}]}
"""

from typing import Any

from app.agents.sources.base import RawPosting, mentions_remote, validate_all
from app.http.polite_fetch import PoliteClient
from app.text import html_to_text

API = "https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true"
BOARD = "https://boards-api.greenhouse.io/v1/boards/{token}"  # {"name": ..., "content": ...}


def to_posting(job: dict[str, Any], company_name: str) -> dict[str, Any]:
    location = (job.get("location") or {}).get("name")
    return {
        "source": "greenhouse",
        "external_id": str(job.get("id", "")),
        "company_name": company_name,
        "title": job.get("title") or "",
        "location": location,
        "remote": mentions_remote(location),
        "description": html_to_text(job.get("content")),
        "apply_url": job.get("absolute_url"),
        "posted_at": job.get("first_published") or job.get("updated_at"),
    }


def collect(
    client: PoliteClient, token: str, company_name: str, known: frozenset[str] = frozenset()
) -> list[RawPosting]:
    data = client.get_json(API.format(token=token))
    return validate_all((to_posting(j, company_name) for j in data.get("jobs", [])), "greenhouse")


def verify(client: PoliteClient, token: str) -> str | None:
    """One call: the board's metadata. Unknown boards answer 404 (raised)."""
    data = client.get_json(BOARD.format(token=token))
    return (data.get("name") or "") if isinstance(data, dict) else None
