"""USAJobs search API, US federal jobs (free key: https://developer.usajobs.gov/apirequest/).

GET https://data.usajobs.gov/api/search?Keyword=..&LocationName=..&DatePosted=7
    &ResultsPerPage=100
    headers: User-Agent: <your email>, Authorization-Key: <key>   (both required by USAJobs)
-> {"SearchResult": {"SearchResultItems": [{"MatchedObjectId", "MatchedObjectDescriptor": {
     PositionID, PositionTitle, PositionURI, ApplyURI: [..], OrganizationName,
     PositionLocationDisplay, PositionSchedule: [{Name}], PublicationStartDate,
     PositionRemuneration: [{MinimumRange, MaximumRange, RateIntervalCode ("PA" = yearly)}],
     UserArea: {Details: {JobSummary, MajorDuties: [..]}}}}]}}

The fixture in tests is written from the API docs (no key was used to record it).
"""

from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

from app.agents.sources.base import RawPosting, employment_type, mentions_remote, validate_all
from app.config import get_settings
from app.http.polite_fetch import PoliteClient

if TYPE_CHECKING:
    from app.agents.feeds import Search

API = "https://data.usajobs.gov/api/search"


def _salary(d: dict[str, Any]) -> dict[str, Any]:
    for pay in d.get("PositionRemuneration") or []:
        if pay.get("RateIntervalCode") == "PA":
            try:
                low, high = int(float(pay["MinimumRange"])), int(float(pay["MaximumRange"]))
            except (KeyError, TypeError, ValueError):
                continue
            return {"salary_min": low, "salary_max": high, "salary_currency": "USD"}
    return {}


def to_posting(item: dict[str, Any]) -> dict[str, Any]:
    d = item.get("MatchedObjectDescriptor") or {}
    details = (d.get("UserArea") or {}).get("Details") or {}
    duties = details.get("MajorDuties") or []
    if isinstance(duties, str):
        duties = [duties]
    description = "\n\n".join([details.get("JobSummary") or "", *duties]).strip()
    schedule = ((d.get("PositionSchedule") or [{}])[0]).get("Name")
    location = d.get("PositionLocationDisplay")
    return {
        "source": "usajobs",
        "external_id": str(item.get("MatchedObjectId") or d.get("PositionID") or ""),
        "company_name": d.get("OrganizationName") or d.get("DepartmentName") or "US Government",
        "title": d.get("PositionTitle") or "",
        "location": location,
        "remote": mentions_remote(location),
        "employment_type": employment_type(schedule),
        "description": description,
        "apply_url": d.get("PositionURI") or (d.get("ApplyURI") or [None])[0],
        "posted_at": d.get("PublicationStartDate"),
        **_salary(d),
    }


def collect(client: PoliteClient, search: "Search") -> list[RawPosting]:
    settings = get_settings()
    key = settings.usajobs_api_key
    if key is None or not settings.usajobs_email or not search.queries:
        return []
    headers = {"User-Agent": settings.usajobs_email, "Authorization-Key": key.get_secret_value()}
    items: list[dict[str, Any]] = []
    for query in search.queries:
        for where in search.locations or [""]:
            params: dict[str, Any] = {"Keyword": query, "DatePosted": 7, "ResultsPerPage": 100}
            if where:
                params["LocationName"] = where
            data = client.get_json(f"{API}?{urlencode(params)}", headers=headers)
            result = (data.get("SearchResult") or {}).get("SearchResultItems") or []
            items.extend(to_posting(i) for i in result)
    return validate_all(items, "usajobs")
