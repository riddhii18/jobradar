"""Jooble job search API (free key: https://jooble.org/api/about).

POST https://jooble.org/api/{key}  {"keywords": <query>, "location": <location>, "page": "1"}
-> {"totalCount": N, "jobs": [{id, title, location, snippet (HTML), salary (text), source,
     type ("Full-time"), link, company, updated}]}

jooble.org/robots.txt (checked 2026-11-26) doesn't disallow /api/. The fixture in tests
is written from the API docs (no key was used to record it).
"""

from typing import TYPE_CHECKING, Any

from app.agents.sources.base import RawPosting, employment_type, mentions_remote, validate_all
from app.config import get_settings
from app.http.polite_fetch import PoliteClient
from app.text import html_to_text

if TYPE_CHECKING:
    from app.agents.feeds import Search

API = "https://jooble.org/api/{key}"


def to_posting(job: dict[str, Any]) -> dict[str, Any]:
    location = job.get("location") or None
    return {
        "source": "jooble",
        "external_id": str(job.get("id", "")),
        "company_name": job.get("company") or "Unknown",
        "title": html_to_text(job.get("title")),
        "location": location,
        "remote": mentions_remote(location),
        "employment_type": employment_type(job.get("type")),
        "description": html_to_text(job.get("snippet")),
        "apply_url": job.get("link"),
        "posted_at": job.get("updated"),
    }


def collect(client: PoliteClient, search: "Search") -> list[RawPosting]:
    key = get_settings().jooble_api_key
    if key is None or not key.get_secret_value() or not search.queries:
        return []
    url = API.format(key=key.get_secret_value())
    items: list[dict[str, Any]] = []
    for query in search.queries:
        for where in search.locations or [""]:
            data = client.post_json(url, {"keywords": query, "location": where, "page": "1"})
            items.extend(to_posting(j) for j in data.get("jobs") or [])
    return validate_all(items, "jooble")
