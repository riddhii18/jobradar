"""Ashby collector: the public Posting API (no key needed).

GET https://api.ashbyhq.com/posting-api/job-board/{name}?includeCompensation=true
-> {"jobs": [{id, title, location, secondaryLocations: [{location}], employmentType
              ("FullTime"...), isRemote, workplaceType, isListed, publishedAt, jobUrl,
              applyUrl, descriptionHtml, descriptionPlain,
              compensation: {summaryComponents: [{compensationType, interval,
                             currencyCode, minValue, maxValue}]}}]}
An unknown board answers 404.
"""

from typing import Any

from app.agents.sources.base import RawPosting, employment_type, validate_all, year_salary
from app.http.polite_fetch import PoliteClient
from app.text import html_to_text

API = "https://api.ashbyhq.com/posting-api/job-board/{token}?includeCompensation=true"

EMPLOYMENT = {"FullTime": "full_time", "PartTime": "part_time", "Intern": "internship",
              "Contract": "contract", "Temporary": "contract"}  # fmt: skip


def _location(job: dict[str, Any]) -> str | None:
    names = [job.get("location")] + [s.get("location") for s in job.get("secondaryLocations") or []]
    names = [n.strip() for n in names if n and n.strip()]
    return " • ".join(dict.fromkeys(names)) or None


def _salary(job: dict[str, Any]) -> dict[str, Any]:
    """The yearly base salary component, if the company publishes one."""
    for part in (job.get("compensation") or {}).get("summaryComponents") or []:
        if part.get("compensationType") == "Salary" and part.get("interval") == "1 YEAR":
            low, high = year_salary(part.get("minValue"), part.get("maxValue"))
            return {"salary_min": low, "salary_max": high,
                    "salary_currency": part.get("currencyCode")}  # fmt: skip
    return {}


def _remote(job: dict[str, Any]) -> bool | None:
    workplace = (job.get("workplaceType") or "").lower()
    if workplace == "remote":
        return True
    if workplace in ("onsite", "hybrid"):
        return False
    return True if job.get("isRemote") else None


def to_posting(job: dict[str, Any], company_name: str) -> dict[str, Any]:
    raw_type = job.get("employmentType")
    return {
        "source": "ashby",
        "external_id": str(job.get("id", "")),
        "company_name": company_name,
        "title": job.get("title") or "",
        "location": _location(job),
        "remote": _remote(job),
        "employment_type": EMPLOYMENT.get(raw_type) or employment_type(raw_type),
        "description": job.get("descriptionPlain") or html_to_text(job.get("descriptionHtml")),
        "apply_url": job.get("jobUrl") or job.get("applyUrl"),
        "posted_at": job.get("publishedAt"),
        **_salary(job),
    }


def collect(
    client: PoliteClient, token: str, company_name: str, known: frozenset[str] = frozenset()
) -> list[RawPosting]:
    data = client.get_json(API.format(token=token))
    jobs = [j for j in data.get("jobs", []) if j.get("isListed", True)]
    return validate_all((to_posting(j, company_name) for j in jobs), "ashby")


def verify(client: PoliteClient, token: str) -> str | None:
    """One call: is this a live Ashby board? (The API has no company name, so None name.)"""
    data = client.get_json(API.format(token=token))
    return "" if isinstance(data, dict) and "jobs" in data else None
