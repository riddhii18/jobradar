"""SmartRecruiters collector: the public Posting API (no key needed).

List, 100 per page:
  GET https://api.smartrecruiters.com/v1/companies/{id}/postings?limit=100&offset=0
  -> {"totalFound": 3, "content": [{id, name (title), releasedDate, ref,
       location: {city, region, country, remote}, typeOfEmployment: {label},
       company: {name}}]}
Detail (description and links), one call per new posting:
  GET .../v1/companies/{id}/postings/{postingId}
  -> {..., "postingUrl", "applyUrl",
      "jobAd": {"sections": {"companyDescription": {title, text (HTML)}, "jobDescription",
                             "qualifications", "additionalInformation"}}}

Like Workday, details are fetched only for postings we haven't stored yet (capped per run).

robots.txt note (checked 2026-11-26): api.smartrecruiters.com allows /v1/companies/ only
for LinkedInBot and disallows every other agent. PoliteClient respects that, so this
collector is dormant: discovery records SmartRecruiters boards as "blocked" and nothing is
polled unless the host is put on PoliteClient's documented API allowlist (see
app/http/polite_fetch.py). The fixture in tests is built from the API docs, not recorded.
"""

from typing import Any

from app.agents.sources.base import RawPosting, employment_type, validate_all
from app.http.polite_fetch import PoliteClient
from app.text import html_to_text

API = "https://api.smartrecruiters.com/v1/companies/{token}/postings"
PAGE_SIZE = 100
MAX_PAGES = 20
MAX_DETAILS_PER_RUN = 40
SECTIONS = ("jobDescription", "qualifications", "additionalInformation", "companyDescription")


def _location(loc: dict[str, Any]) -> str | None:
    parts = [loc.get("city"), loc.get("region"), loc.get("country", "").upper() or None]
    text = ", ".join(p for p in parts if p)
    if loc.get("remote"):
        text = f"{text} (Remote)" if text else "Remote"
    return text or None


def _description(detail: dict[str, Any]) -> str:
    sections = ((detail.get("jobAd") or {}).get("sections")) or {}
    parts = []
    for key in SECTIONS:
        section = sections.get(key) or {}
        body = html_to_text(section.get("text"))
        if body:
            parts.append(f"{section.get('title') or ''}\n{body}".strip())
    return "\n\n".join(parts)


def to_posting(item: dict[str, Any], detail: dict[str, Any] | None, company_name: str):
    loc = item.get("location") or {}
    posting: dict[str, Any] = {
        "source": "smartrecruiters",
        "external_id": str(item.get("id", "")),
        "company_name": company_name,
        "title": item.get("name") or "",
        "location": _location(loc),
        "remote": True if loc.get("remote") else None,
        "employment_type": employment_type((item.get("typeOfEmployment") or {}).get("label")),
        "posted_at": item.get("releasedDate"),
    }
    if detail is not None:
        posting["description"] = _description(detail)
        posting["apply_url"] = detail.get("postingUrl") or detail.get("applyUrl")
    return posting


def collect(
    client: PoliteClient, token: str, company_name: str, known: frozenset[str] = frozenset()
) -> list[RawPosting]:
    base = API.format(token=token)
    items: list[dict[str, Any]] = []
    for page in range(MAX_PAGES):
        data = client.get_json(f"{base}?limit={PAGE_SIZE}&offset={page * PAGE_SIZE}")
        content = data.get("content") or []
        items.extend(content)
        if len(content) < PAGE_SIZE or len(items) >= int(data.get("totalFound") or 0):
            break
    out = []
    details_left = MAX_DETAILS_PER_RUN
    for item in items:
        if str(item.get("id")) in known:
            out.append(to_posting(item, None, company_name))
        elif details_left > 0:
            details_left -= 1
            out.append(to_posting(item, client.get_json(f"{base}/{item['id']}"), company_name))
    return validate_all(out, "smartrecruiters")


def verify(client: PoliteClient, token: str) -> str | None:
    data = client.get_json(f"{API.format(token=token)}?limit=1")
    content = data.get("content") if isinstance(data, dict) else None
    if content is None:
        return None
    return ((content[0].get("company") or {}).get("name") or "") if content else ""
