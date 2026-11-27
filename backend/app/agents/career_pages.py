"""Career-Page Reader agent: jobs from a company's own careers page (no known ATS).

For companies I add as a custom careers page (`ats="custom"`) and watch. Many such pages
build their job list with JavaScript, so a plain HTTP GET often sees an empty shell; a
headless Chromium (Playwright) renders the page like a browser would.

Per company, per run:
1. robots.txt is checked through the PoliteClient BEFORE the browser opens a page, and
   each page load takes a turn in the per-host limit (at least
   CAREER_PAGE_MIN_INTERVAL_SECONDS apart).
2. The rendered HTML is cleaned to visible text plus links (scripts, styles, svg dropped).
   Up to CAREER_PAGE_MAX_PAGES pages: the careers URL, then "next page" links on the
   same site.
3. sha256 of the cleaned text. Same as last time -> stop: no LLM call, nothing changes.
4. Changed -> the LLM extracts {jobs: [{title, location, url, team}]} (Pydantic-checked)
   from at most CAREER_PAGE_MAX_CHARS characters. The list is diffed by job URL against
   what we stored: new ones go to the Organizer (`source=career_page`), vanished ones are
   deactivated. The hash is saved only after a successful extraction, so a failed LLM call
   is retried next run.
Links on the page that point at a supported ATS board are also queued for Discovery.
"""

import hashlib
import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime
from html.parser import HTMLParser
from typing import Protocol
from urllib.parse import urldefrag, urljoin, urlsplit

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.agents import discovery
from app.agents.organizer import organize_career_page
from app.agents.sources.base import RawPosting
from app.config import get_settings
from app.http.polite_fetch import PoliteClient, RobotsDisallowed
from app.llm import complete_structured
from app.models import Company

log = logging.getLogger(__name__)

SOURCE = "career_page"
NEXT_PAGE = re.compile(r"^(next|next page|more jobs|load more|show more|›|»|>|\d{1,2})$", re.I)


# ---------- the browser (a small interface, so tests never start Chromium) ----------


class Browser(Protocol):
    def render(self, url: str) -> str:
        """The page's HTML after its scripts ran."""
        ...


class PlaywrightBrowser:
    """Headless Chromium. Images, fonts and media are not downloaded (text is enough)."""

    def __init__(self, page, timeout_ms: int) -> None:
        self.page = page
        self.timeout_ms = timeout_ms

    def render(self, url: str) -> str:
        self.page.goto(url, wait_until="networkidle", timeout=self.timeout_ms)
        return self.page.content()


@contextmanager
def open_browser() -> Iterator[Browser]:
    from playwright.sync_api import sync_playwright  # only the worker image has Chromium

    from app.http.polite_fetch import user_agent

    s = get_settings()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context = browser.new_context(user_agent=user_agent())
            page = context.new_page()
            blocked = ("image", "font", "media")
            page.route(
                "**/*",
                lambda route: (
                    route.abort() if route.request.resource_type in blocked else route.continue_()
                ),
            )
            yield PlaywrightBrowser(page, int(s.career_page_timeout_seconds * 1000))
        finally:
            browser.close()


# ---------- cleaning ----------


@dataclass
class CleanPage:
    text: str
    links: list[tuple[str, str]] = field(default_factory=list)  # (link text, absolute URL)


class _Cleaner(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "template", "head", "iframe"}
    BLOCK = {"p", "div", "li", "tr", "br", "h1", "h2", "h3", "h4", "h5", "section", "article"}

    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.parts: list[str] = []
        self.links: list[tuple[str, str]] = []
        self._skip = 0
        self._href: str | None = None
        self._link_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.SKIP:
            self._skip += 1
        elif tag == "a" and not self._skip:
            href = (dict(attrs).get("href") or "").strip()
            if href and not href.startswith(("javascript:", "mailto:", "tel:", "#")):
                self._href = urldefrag(urljoin(self.base_url, href))[0]
                self._link_text = []
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag == "a" and self._href:
            text = " ".join(" ".join(self._link_text).split())
            if self._href.startswith(("http://", "https://")):
                self.links.append((text, self._href))
            self._href = None
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        self.parts.append(data)
        if self._href:
            self._link_text.append(data)


def clean_html(html: str, base_url: str) -> CleanPage:
    cleaner = _Cleaner(base_url)
    cleaner.feed(html)
    cleaner.close()
    lines = (" ".join(line.split()) for line in "".join(cleaner.parts).splitlines())
    text = "\n".join(line for line in lines if line)
    seen: set[str] = set()
    links = []
    for text_, url in cleaner.links:
        if url not in seen:
            seen.add(url)
            links.append((text_, url))
    return CleanPage(text, links)


def next_pages(page: CleanPage, current: str, visited: set[str]) -> list[str]:
    """Same-site pagination links ("Next", "2", "»"), in page order."""
    host = urlsplit(current).hostname
    return [
        url
        for text, url in page.links
        if NEXT_PAGE.match(text.strip()) and urlsplit(url).hostname == host and url not in visited
    ]


def page_bundle(pages: list[CleanPage], max_chars: int) -> str:
    """What is hashed and sent to the LLM: each page's text, then its links."""
    chunks = []
    for page in pages:
        links = "\n".join(f"- {text or '(no text)'} -> {url}" for text, url in page.links)
        chunks.append(f"{page.text}\n\nLinks:\n{links}")
    return "\n\n=== next page ===\n\n".join(chunks)[:max_chars]


def digest(bundle: str) -> str:
    return hashlib.sha256(bundle.encode()).hexdigest()


# ---------- extraction ----------


class CareerJob(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    location: str | None = Field(None, max_length=500)
    url: str | None = Field(None, max_length=1000, description="The job's own link, as listed")
    team: str | None = Field(None, max_length=255)


class CareerJobs(BaseModel):
    jobs: list[CareerJob] = Field(default_factory=list, max_length=300)


INSTRUCTIONS = """You read the text and links of a company's careers page.
List every open job posting on it. Rules:
- Only real job postings. Not navigation, departments without a role, blog posts, or
  generic "join our talent community" links.
- title exactly as written; location and team if shown, else null.
- url: the link that leads to that one job (copy it exactly from the Links list), or null.
- If the page has no job postings, return {"jobs": []}."""


def external_id(url: str | None, title: str, location: str | None) -> str:
    key = url or f"{title}|{location or ''}"
    return hashlib.sha1(key.encode()).hexdigest()


def to_postings(company: Company, found: CareerJobs, page_url: str) -> list[RawPosting]:
    postings: dict[str, RawPosting] = {}
    for job in found.jobs:
        url = urljoin(page_url, job.url) if job.url else None
        if url and not url.startswith(("http://", "https://")):
            url = None
        ext = external_id(url, job.title, job.location)
        team = f" ({job.team})" if job.team else ""
        postings[ext] = RawPosting(
            source=SOURCE,
            external_id=ext,
            company_name=company.name,
            title=job.title,
            location=job.location,
            description=f"{job.title}{team} at {company.name}. Listed on its careers page.",
            apply_url=url or company.careers_url,
        )
    return list(postings.values())


# ---------- the agent ----------


@dataclass
class PageResult:
    pages: int = 0
    unchanged: bool = False
    jobs_found: int = 0
    new: int = 0
    updated: int = 0
    deactivated: int = 0
    boards_discovered: int = 0

    def as_dict(self) -> dict:
        return asdict(self)


def render_pages(company: Company, browser: Browser, client: PoliteClient) -> list[CleanPage]:
    s = get_settings()
    assert company.careers_url
    queue, visited, pages = [company.careers_url], set(), []
    while queue and len(pages) < s.career_page_max_pages:
        url = queue.pop(0)
        if url in visited:
            continue
        visited.add(url)
        if not client.allowed(url):  # robots.txt first, before the browser touches the site
            if not pages:
                raise RobotsDisallowed(url)
            continue
        client.wait_turn(url, s.career_page_min_interval_seconds)
        page = clean_html(browser.render(url), url)
        pages.append(page)
        queue += next_pages(page, url, visited)
    return pages


def read_company(
    db: Session, company: Company, browser: Browser, client: PoliteClient, now: datetime
) -> PageResult:
    """Steps 1-4 for one company. Raises RobotsDisallowed, LLMError. The caller commits."""
    s = get_settings()
    pages = render_pages(company, browser, client)
    result = PageResult(pages=len(pages))
    bundle = page_bundle(pages, s.career_page_max_chars)
    page_hash = digest(bundle)
    if page_hash == company.page_hash:
        result.unchanged = True
        return result
    found = complete_structured(
        db,
        purpose="career_page",
        instructions=INSTRUCTIONS,
        user_input=f"Company: {company.name}\nPage: {company.careers_url}\n\n{bundle}",
        schema=CareerJobs,
    )
    postings = to_postings(company, found, company.careers_url or "")
    organized = organize_career_page(db, company, postings, now)
    result.jobs_found = len(postings)
    result.new, result.updated = organized.new, organized.updated
    result.deactivated = organized.deactivated
    urls = [url for page in pages for _, url in page.links]
    result.boards_discovered = discovery.record_urls(
        db, urls, "manual", dict.fromkeys(urls, company.name)
    )
    company.page_hash = page_hash
    return result
