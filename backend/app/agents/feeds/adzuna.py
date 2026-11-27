"""Adzuna job search API (free key: https://developer.adzuna.com/signup).

GET https://api.adzuna.com/v1/api/jobs/{country}/search/1
    ?app_id=..&app_key=..&what=<query>&where=<location>&results_per_page=50
    &max_days_old=7&content-type=application/json
-> {"count": N, "results": [{id, title, description (a snippet), created,
     company: {display_name}, location: {display_name}, redirect_url,
     salary_min, salary_max, salary_is_predicted ("0"/"1"), contract_time ("full_time")}]}

One page per (query, location), at most `feed_max_queries` queries a day: far under the
free tier's limits. `redirect_url` is an Adzuna link, so it rarely feeds Discovery.
The fixture in tests is written from the API docs (no key was used to record it).
"""

from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

from app.agents.sources.base import RawPosting, employment_type, mentions_remote, validate_all
from app.config import get_settings
from app.http.polite_fetch import PoliteClient

if TYPE_CHECKING:
    from app.agents.feeds import Search

API = "https://api.adzuna.com/v1/api/jobs/{country}/search/1"


def _int(v: Any) -> int | None:
    return int(v) if isinstance(v, int | float) and v > 0 else None


def to_posting(job: dict[str, Any]) -> dict[str, Any]:
    location = (job.get("location") or {}).get("display_name")
    predicted = str(job.get("salary_is_predicted", "0")) == "1"  # Adzuna's own guess: skip
    low = None if predicted else _int(job.get("salary_min"))
    high = None if predicted else _int(job.get("salary_max"))
    return {
        "source": "adzuna",
        "external_id": str(job.get("id", "")),
        "company_name": (job.get("company") or {}).get("display_name") or "Unknown",
        "title": job.get("title") or "",
        "location": location,
        "remote": mentions_remote(location),
        "employment_type": employment_type(job.get("contract_time")),
        "salary_min": low,
        "salary_max": high,
        "salary_currency": "USD" if low or high else None,
        "description": job.get("description") or "",
        "apply_url": job.get("redirect_url"),
        "posted_at": job.get("created"),
    }


def collect(client: PoliteClient, search: "Search") -> list[RawPosting]:
    settings = get_settings()
    if not (settings.adzuna_app_id and settings.adzuna_app_key) or not search.queries:
        return []
    url = API.format(country=settings.adzuna_country)
    items: list[dict[str, Any]] = []
    for query in search.queries:
        for where in search.locations or [""]:
            params: dict[str, Any] = {
                "app_id": settings.adzuna_app_id,
                "app_key": settings.adzuna_app_key.get_secret_value(),
                "what": query,
                "results_per_page": 50,
                "max_days_old": 7,
                "content-type": "application/json",
            }
            if where:
                params["where"] = where
            data = client.get_json(f"{url}?{urlencode(params)}")
            items.extend(to_posting(j) for j in data.get("results") or [])
    return validate_all(items, "adzuna")
