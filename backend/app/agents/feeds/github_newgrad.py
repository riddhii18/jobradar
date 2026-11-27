"""Community new-grad job lists on GitHub, read from their raw README files (no key).

- SimplifyJobs/New-Grad-Positions: an HTML table, one <tr> per job:
    <td>company (link)</td><td>role</td><td>location(s)</td><td>apply links</td><td>age</td>
  "↳" in the company cell = same company as the row above; "🔒" instead of the apply
  links = closed. Many locations come as <details><summary>N locations</summary>a</br>b.
- speedyapply/2026-SWE-College-Jobs (NEW_GRAD_USA.md): a Markdown table with the
  columns Company | Position | Location | Salary | Posting | Age.

raw.githubusercontent.com has no robots.txt (404 = allowed). Both files are fetched once a
day. The lists only give company, title, location and link, so the job's description is
a one-line stub until Discovery adds the company's own board, whose copy then wins dedupe.
"""

import hashlib
import html
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app.agents.sources.base import RawPosting, validate_all
from app.http.polite_fetch import PoliteClient

if TYPE_CHECKING:
    from app.agents.feeds import Search

LISTS = {
    "SimplifyJobs/New-Grad-Positions":
        "https://raw.githubusercontent.com/SimplifyJobs/New-Grad-Positions/dev/README.md",
    "speedyapply/2026-SWE-College-Jobs":
        "https://raw.githubusercontent.com/speedyapply/2026-SWE-College-Jobs/main/NEW_GRAD_USA.md",
}  # fmt: skip

CLOSED = "🔒"
SAME_COMPANY = "↳"
TRACKING_PARAMS = re.compile(r"^(utm_|ref$|source$|gh_src$)", re.IGNORECASE)
TAG = re.compile(r"<[^>]+>")
HREF = re.compile(r'href="([^"]+)"')
ROW = re.compile(r"<tr>(.*?)</tr>", re.DOTALL)
CELL = re.compile(r"<td[^>]*>(.*?)</td>", re.DOTALL)


def clean_url(url: str) -> str:
    """Drop tracking parameters (utm_*, ref=Simplify) so the same job keeps one id."""
    parts = urlsplit(html.unescape(url))
    query = [(k, v) for k, v in parse_qsl(parts.query) if not TRACKING_PARAMS.match(k)]
    return urlunsplit(parts._replace(query=urlencode(query), fragment=""))


def text_of(cell: str) -> str:
    cell = re.sub(r"<summary>.*?</summary>", "", cell, flags=re.DOTALL)
    cell = re.sub(r"</?br\s*/?>", " • ", cell)
    text = html.unescape(TAG.sub("", cell)).replace("**", "")
    return " ".join(text.split()).strip(" •")


def age_to_date(age: str, now: datetime) -> datetime | None:
    """'3d' -> 3 days ago, '2mo' -> ~60 days ago, '1w' -> 7 days ago."""
    m = re.fullmatch(r"(\d+)\s*(d|w|mo|m|y)", age.strip().lower())
    if not m:
        return None
    days = int(m.group(1)) * {"d": 1, "w": 7, "mo": 30, "m": 30, "y": 365}[m.group(2)]
    return now - timedelta(days=days)


def _posting(company: str, title: str, location: str, link: str, age: str, repo: str, now):
    url = clean_url(link)
    return {
        "source": "github_newgrad",
        "external_id": hashlib.sha1(url.encode()).hexdigest(),
        "company_name": company,
        "title": title,
        "location": location or None,
        "remote": True if "remote" in location.lower() else None,
        "employment_type": "full_time",
        "description": f"{title} at {company} ({location}). New-grad role listed on {repo}.",
        "apply_url": url,
        "posted_at": age_to_date(age, now),
    }


def parse_simplify(text: str, repo: str, now: datetime) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    company = ""
    for row in ROW.findall(text):
        cells = CELL.findall(row)
        if len(cells) < 4:
            continue  # a header or layout row
        name = text_of(cells[0])
        company = company if name == SAME_COMPANY else name
        apply_cell = cells[3]
        if CLOSED in apply_cell or not company:
            continue
        links = HREF.findall(apply_cell)
        if not links:
            continue
        age = text_of(cells[4]) if len(cells) > 4 else ""
        title, location = text_of(cells[1]), text_of(cells[2])
        rows.append(_posting(company, title, location, links[0], age, repo, now))
    return rows


def parse_markdown_table(text: str, repo: str, now: datetime) -> list[dict[str, Any]]:
    """A Markdown table whose header names the columns (Company, Position/Role, ...)."""
    rows: list[dict[str, Any]] = []
    columns: dict[str, int] | None = None
    company = ""
    for line in text.splitlines():
        if not line.startswith("|"):
            columns = None if columns and not line.strip() else columns
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        lowered = [c.lower() for c in cells]
        if "company" in lowered:
            columns = {name: i for i, name in enumerate(lowered)}
            continue
        if columns is None or set(line) <= set("|-: "):
            continue

        def cell(*names: str, cells=cells, columns=columns) -> str:
            for n in names:
                if n in columns and columns[n] < len(cells):
                    return cells[columns[n]]
            return ""

        name = text_of(cell("company"))
        company = company if name == SAME_COMPANY else name
        apply_cell = cell("posting", "application", "apply", "link")
        if CLOSED in apply_cell or not company:
            continue
        links = HREF.findall(apply_cell) or re.findall(r"\]\((https?://[^)]+)\)", apply_cell)
        if not links:
            continue
        rows.append(
            _posting(company, text_of(cell("position", "role", "title")),
                     text_of(cell("location")), links[0], text_of(cell("age")), repo, now)
        )  # fmt: skip
    return rows


def parse(text: str, repo: str, now: datetime) -> list[dict[str, Any]]:
    if "<tr>" in text:
        return parse_simplify(text, repo, now)
    return parse_markdown_table(text, repo, now)


def collect(client: PoliteClient, search: "Search | None" = None) -> list[RawPosting]:
    """Every open row of every list. One failing list fails the feed: the feed is
    'complete', so a partial read would wrongly count the other list's jobs as gone."""
    now = datetime.now(UTC)
    items: list[dict[str, Any]] = []
    for repo, url in LISTS.items():
        items.extend(parse(client.get(url).text, repo, now))
    return validate_all(items, "github_newgrad")
