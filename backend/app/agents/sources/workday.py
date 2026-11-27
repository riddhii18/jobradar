"""Workday collector: the JSON API behind every Workday career site (no key needed).

List, 20 per page:
  POST https://{tenant}.{wdN}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs
       {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": ""}
  -> {"total": 123, "jobPostings": [{title, externalPath, locationsText, postedOn,
                                     bulletFields: [req id]}]}
Detail (the description), one call per posting:
  GET  .../wday/cxs/{tenant}/{site}/job/{path after /job}
  -> {"jobPostingInfo": {title, jobDescription (HTML), location, timeType,
                         startDate, externalUrl, jobReqId, ...}}

The list has no description, so details are fetched only for postings we haven't stored
yet, at most `MAX_DETAILS_PER_RUN` per board per run. New postings over that cap are left
for the next run. Known postings come back as "listing only" postings: the Organizer
updates their title/location and keeps the stored description.

Workday reports "total" up to 2000, so big tenants need many pages (MAX_PAGES caps it).
"""

import re
from datetime import UTC, datetime, timedelta
from typing import Any

from app.agents.sources.base import RawPosting, employment_type, mentions_remote, validate_all
from app.ats import workday_parts
from app.http.polite_fetch import PoliteClient
from app.text import html_to_text

PAGE_SIZE = 20  # the API refuses larger pages
MAX_PAGES = 100  # 2000 postings: Workday's own cap on "total"
MAX_DETAILS_PER_RUN = 40


def api_base(token: str) -> str:
    tenant, dc, site = workday_parts(token)
    return f"https://{tenant}.{dc}.myworkdayjobs.com/wday/cxs/{tenant}/{site}"


def external_id(external_path: str) -> str:
    """'/job/India-Bengaluru/Power-Architecture-Engineer_JR2030662' -> last part (stable)."""
    return external_path.rstrip("/").rsplit("/", 1)[-1]


def posted_on(text: str | None, today: datetime) -> datetime | None:
    """Workday only says 'Posted Today', 'Posted Yesterday', 'Posted 3 Days Ago',
    'Posted 30+ Days Ago'. Turn that into an approximate date."""
    if not text:
        return None
    s = text.lower()
    if "today" in s:
        return today
    if "yesterday" in s:
        return today - timedelta(days=1)
    if m := re.search(r"(\d+)\+?\s+days?", s):
        return today - timedelta(days=int(m.group(1)))
    return None


def _page(client: PoliteClient, base: str, offset: int) -> dict[str, Any]:
    body = {"appliedFacets": {}, "limit": PAGE_SIZE, "offset": offset, "searchText": ""}
    return client.post_json(f"{base}/jobs", body)


def list_postings(client: PoliteClient, token: str) -> list[dict[str, Any]]:
    base = api_base(token)
    first = _page(client, base, 0)
    postings = list(first.get("jobPostings") or [])
    total = int(first.get("total") or 0)
    offset = PAGE_SIZE
    while offset < total and offset < MAX_PAGES * PAGE_SIZE:
        page = _page(client, base, offset).get("jobPostings") or []
        if not page:
            break
        postings.extend(page)
        offset += PAGE_SIZE
    return [p for p in postings if p.get("externalPath")]


def to_posting(
    item: dict[str, Any], detail: dict[str, Any] | None, company_name: str, token: str
) -> dict[str, Any]:
    """A full posting when we have the detail, else a listing-only one (no description)."""
    location = item.get("locationsText")
    posting: dict[str, Any] = {
        "source": "workday",
        "external_id": external_id(item["externalPath"]),
        "company_name": company_name,
        "title": item.get("title") or "",
        "location": location,
    }
    if detail is None:
        return posting
    info = detail.get("jobPostingInfo") or {}
    location = info.get("location") or location
    today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    tenant, dc, site = workday_parts(token)
    return {
        **posting,
        "title": info.get("title") or posting["title"],
        "location": location,
        "remote": mentions_remote(location),
        "employment_type": employment_type(info.get("timeType")),
        "description": html_to_text(info.get("jobDescription")),
        "apply_url": info.get("externalUrl")
        or f"https://{tenant}.{dc}.myworkdayjobs.com/{site}{item['externalPath']}",
        "posted_at": posted_on(item.get("postedOn") or info.get("postedOn"), today),
    }


def collect(
    client: PoliteClient, token: str, company_name: str, known: frozenset[str] = frozenset()
) -> list[RawPosting]:
    base = api_base(token)
    items = list_postings(client, token)
    out: list[dict[str, Any]] = []
    details_left = MAX_DETAILS_PER_RUN
    for item in items:
        if external_id(item["externalPath"]) in known:
            out.append(to_posting(item, None, company_name, token))
        elif details_left > 0:
            details_left -= 1
            detail = client.get_json(base + item["externalPath"])
            out.append(to_posting(item, detail, company_name, token))
        # else: a new posting over the cap; picked up by a later run
    return validate_all(out, "workday")


def verify(client: PoliteClient, token: str) -> str | None:
    data = client.post_json(
        f"{api_base(token)}/jobs", {"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": ""}
    )
    return "" if isinstance(data, dict) and "jobPostings" in data else None
