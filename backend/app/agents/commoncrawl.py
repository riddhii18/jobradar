"""Common Crawl seed agent: find thousands of company job boards for free.

Common Crawl crawls billions of pages a month and publishes an index of every URL it saw
(the CDX index). Asking it "which URLs did you see under boards.greenhouse.io/*?" lists
companies' Greenhouse boards without crawling anything ourselves.

1. `latest_cdx_api`: https://index.commoncrawl.org/collinfo.json lists the crawls, newest
   first; each has a "cdx-api" URL, e.g. https://index.commoncrawl.org/CC-MAIN-2026-47-index
2. `cdx_urls`: for each URL pattern of an ATS, ask how many result pages there are
   (`showNumPages=true` -> {"pages": N}), then read pages with
   `output=json&fl=url&collapse=urlkey&page=i` (one JSON object per line: {"url": ...}).
3. Every URL goes through the ATS patterns (app/ats.py); unique tokens are queued as
   discovery candidates (`discovered_via="commoncrawl"`), at most `limit` new ones per ATS.
   The hourly Discovery task then verifies them gently (one API call each).

Runs monthly (Beat, see app/worker.py) and from the CLI:
    python -m app.cli discover-commoncrawl --ats greenhouse --limit 200
It uses its own PoliteClient with a slow rate (COMMONCRAWL_MIN_INTERVAL_SECONDS): the index
server is shared by everyone and asks clients to be gentle.

robots.txt note (checked 2026-11-26): index.commoncrawl.org allows only its info pages
(/, collinfo.json...) and disallows the CDX endpoints for every crawler. The CDX server is
Common Crawl's public API, published for programs, so the owner put this host on the
documented API allowlist (ROBOTS_EXEMPT_API_HOSTS in app/http/polite_fetch.py): robots.txt
is skipped, the slow rate limit is not. Without that entry this agent reports "blocked".
The CDX test fixtures were written from the API docs while the host was still treated as
blocked (collinfo.json is a real recording).
"""

import json
import logging
from collections.abc import Iterator
from dataclasses import dataclass, field
from urllib.parse import quote

from sqlalchemy.orm import Session

from app.agents.discovery import record_boards
from app.ats import detect_ats
from app.config import get_settings
from app.http.polite_fetch import PoliteClient, RobotsDisallowed

log = logging.getLogger(__name__)

COLLINFO = "https://index.commoncrawl.org/collinfo.json"

# CDX URL patterns per ATS. "host/*" = prefix match; "*.domain" = every subdomain.
CDX_PATTERNS: dict[str, list[str]] = {
    "greenhouse": ["boards.greenhouse.io/*", "job-boards.greenhouse.io/*"],
    "lever": ["jobs.lever.co/*"],
    "ashby": ["jobs.ashbyhq.com/*"],
    "workday": ["*.myworkdayjobs.com"],
    "smartrecruiters": ["jobs.smartrecruiters.com/*"],
    "workable": ["apply.workable.com/*"],
}


@dataclass
class SeedStats:
    index: str = ""
    urls_seen: int = 0
    boards_found: int = 0
    queued: int = 0
    blocked: list[str] = field(default_factory=list)  # patterns robots.txt refused

    def as_dict(self) -> dict:
        return dict(self.__dict__)


def make_client() -> PoliteClient:
    return PoliteClient(min_interval=get_settings().commoncrawl_min_interval_seconds, timeout=120.0)


def latest_cdx_api(client: PoliteClient) -> tuple[str, str]:
    """(crawl id, cdx-api URL) of the newest crawl."""
    crawls = client.get_json(COLLINFO)
    newest = crawls[0]
    return newest["id"], newest["cdx-api"]


def cdx_urls(client: PoliteClient, api: str, pattern: str, max_pages: int) -> Iterator[str]:
    """Every URL the crawl saw for this pattern, page by page (lazily)."""
    query = f"{api}?url={quote(pattern, safe='*/')}"
    info = client.get_json(f"{query}&showNumPages=true")
    pages = int(info.get("pages") or 0) if isinstance(info, dict) else 0
    for page in range(min(pages, max_pages)):
        text = client.get(f"{query}&output=json&fl=url&collapse=urlkey&page={page}").text
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                url = json.loads(line).get("url")
            except (json.JSONDecodeError, AttributeError):
                continue
            if url:
                yield url


def seed(
    db: Session,
    client: PoliteClient,
    ats_names: list[str],
    limit: int,
    max_pages: int | None = None,
) -> SeedStats:
    """Queue up to `limit` new boards per ATS from the newest crawl. Commits."""
    max_pages = max_pages or get_settings().commoncrawl_max_pages
    stats = SeedStats()
    try:
        stats.index, api = latest_cdx_api(client)
    except RobotsDisallowed:
        log.warning("commoncrawl: robots.txt disallows %s", COLLINFO)
        stats.blocked.append(COLLINFO)
        return stats
    for ats in ats_names:
        boards: dict[tuple[str, str], str] = {}
        for pattern in CDX_PATTERNS[ats]:
            try:
                for url in cdx_urls(client, api, pattern, max_pages):
                    stats.urls_seen += 1
                    found = detect_ats(url)
                    if found and found[0] == ats:
                        boards.setdefault(found, url)
                    if len(boards) >= limit * 3:  # plenty to pick `limit` new ones from
                        break
            except RobotsDisallowed:
                log.warning("commoncrawl: robots.txt disallows the CDX query for %s", pattern)
                stats.blocked.append(pattern)
        stats.boards_found += len(boards)
        stats.queued += record_boards(db, boards, "commoncrawl", limit=limit)
        db.commit()
    log.info("commoncrawl seed: %s", stats.as_dict())
    return stats
