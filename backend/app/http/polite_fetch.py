"""Polite HTTP client used by every collector.

Rules it enforces on every request:
- an identifying User-Agent, so site owners can see who is calling;
- robots.txt is checked (and cached per host) before fetching any URL;
- per-host rate limit: at least `min_interval` seconds between requests to the same host,
  or the robots.txt `Crawl-delay` if that is longer;
- timeouts, and retries with exponential backoff on 429 / 5xx / network errors
  (honouring a numeric `Retry-After` header).

The limiter lives in memory, so it is per worker process. With N worker processes a host
can see up to N requests per interval, which is still gentle for public JSON APIs.
"""

import logging
import time
from collections.abc import Callable
from functools import lru_cache
from typing import Any
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from app.config import get_settings

log = logging.getLogger(__name__)

ROBOTS_TTL_SECONDS = 24 * 3600
# A robots.txt that couldn't be fetched (429, 5xx, timeout) means "disallow", but only for a
# short while: one rate-limit blip mustn't block a host for a day (M9 Docker check).
ROBOTS_RETRY_SECONDS = 10 * 60

# Documented public APIs whose robots.txt says "Disallow: /" to keep web crawlers out,
# while the provider publishes the API for programs to call (often with a key it issued).
# A host listed here skips the robots.txt check but keeps every other rule (rate limit,
# retries, User-Agent). Each entry needs a written reason. Only JSON/API hosts, never HTML
# pages. The owner decided this list on 2026-11-26 (docs/interview/07-company-registry.md).
# Deliberately NOT listed: api.smartrecruiters.com (its robots.txt names the agents it
# allows), so the SmartRecruiters collector stays skipped with reason "robots".
# Add a host with one line: "host": "why this API may be called despite robots.txt".
ROBOTS_EXEMPT_API_HOSTS: dict[str, str] = {
    "api.adzuna.com": "official keyed job-search API; use governed by Adzuna's API terms",
    "data.usajobs.gov": "official keyed USAJobs API; use governed by its API terms",
    "index.commoncrawl.org": "Common Crawl's public CDX index API, published for programs",
    "data.commoncrawl.org": "Common Crawl data; its robots.txt comment welcomes downloads",
}
MAX_BACKOFF_SECONDS = 60.0

# Hosts that are really one service: every Workday tenant (acme.wd5.myworkdayjobs.com) sits
# behind the same front door, which throttled us (HTTP 429 for every tenant) when tenants
# were each given their own turn. They share one rate-limit turn; robots.txt stays per host.
SHARED_RATE_LIMIT_SUFFIXES = (".myworkdayjobs.com",)


def rate_key(host: str) -> str:
    """The rate-limit bucket for a host: the shared service for grouped hosts, else itself."""
    for suffix in SHARED_RATE_LIMIT_SUFFIXES:
        if host.endswith(suffix):
            return suffix.lstrip(".")
    return host


class RobotsDisallowed(Exception):
    """robots.txt does not allow us to fetch this URL."""


class RobotsUnavailable(RobotsDisallowed):
    """robots.txt couldn't be fetched (429, 5xx, timeout), so we don't fetch for now.
    A temporary refusal: callers that remember refusals should retry later."""


def user_agent() -> str:
    contact = get_settings().crawler_contact
    return f"JobRadar/0.1 (personal job finder; {contact})" if contact else "JobRadar/0.1"


class PoliteClient:
    def __init__(
        self,
        *,
        min_interval: float = 1.0,
        max_retries: int = 3,
        timeout: float = 20.0,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.min_interval = min_interval
        self.max_retries = max_retries
        self._clock = clock
        self._sleep = sleep
        self._http = httpx.Client(
            headers={"User-Agent": user_agent(), "Accept": "application/json"},
            timeout=httpx.Timeout(timeout, connect=10.0),
            follow_redirects=True,
            transport=transport,
        )
        self._last_request: dict[str, float] = {}  # host -> clock() of the last request
        self._robots: dict[str, tuple[float, RobotFileParser]] = {}  # host -> (expires, rules)

    # ---------- public ----------

    def get_json(self, url: str, headers: dict[str, str] | None = None) -> Any:
        return self.get(url, headers=headers).json()

    def get(self, url: str, headers: dict[str, str] | None = None) -> httpx.Response:
        self._check_robots(url)
        return self._request("GET", url, headers=headers)

    def post_json(self, url: str, body: Any, headers: dict[str, str] | None = None) -> Any:
        """POST a JSON body and return the JSON answer (Workday and Jooble search this way).
        Same robots.txt check, rate limit and retries as GET."""
        self._check_robots(url)
        return self._request("POST", url, body=body, headers=headers).json()

    def _check_robots(self, url: str) -> None:
        if not self.allowed(url):
            host = urlsplit(url).netloc
            unavailable = host in self._robots and self._robots[host][1].disallow_all
            raise RobotsUnavailable(url) if unavailable else RobotsDisallowed(url)

    def allowed(self, url: str) -> bool:
        if urlsplit(url).hostname in ROBOTS_EXEMPT_API_HOSTS:
            return True
        return self._rules(url).can_fetch(user_agent(), url)

    def wait_turn(self, url: str, min_interval: float | None = None) -> None:
        """Take a turn for a request made outside this client (the Career-Page Reader's
        headless browser), so it shares the per-host limit. `min_interval` can only make
        the gap longer than the client's own."""
        host = urlsplit(url).netloc
        if min_interval is not None and min_interval > self._interval(host):
            last = self._last_request.get(rate_key(host))
            if last is not None:
                wait = last + min_interval - self._clock()
                if wait > 0:
                    self._sleep(wait)
            self._last_request[rate_key(host)] = self._clock()
            return
        self._wait_turn(host)

    # ---------- rate limit ----------

    def _interval(self, host: str) -> float:
        cached = self._robots.get(host)
        delay = cached[1].crawl_delay(user_agent()) if cached else None
        return max(self.min_interval, float(delay or 0))

    def _wait_turn(self, host: str) -> None:
        key = rate_key(host)
        last = self._last_request.get(key)
        if last is not None:
            wait = last + self._interval(host) - self._clock()
            if wait > 0:
                self._sleep(wait)
        self._last_request[key] = self._clock()

    # ---------- robots.txt ----------

    def _rules(self, url: str) -> RobotFileParser:
        parts = urlsplit(url)
        host = parts.netloc
        cached = self._robots.get(host)
        if cached and self._clock() < cached[0]:
            return cached[1]
        rules = RobotFileParser()
        ttl = ROBOTS_TTL_SECONDS
        try:
            resp = self._request("GET", f"{parts.scheme}://{host}/robots.txt", raise_4xx=False)
            if resp.status_code >= 400:
                rules.allow_all = True  # no robots.txt (404 etc.) means no restrictions
            else:
                rules.parse(resp.text.splitlines())
        except httpx.HTTPError:
            # Server error or unreachable: RFC 9309 says assume everything is disallowed.
            log.warning("robots.txt for %s unavailable; treating as disallow", host)
            rules.disallow_all = True
            ttl = ROBOTS_RETRY_SECONDS
        rules.modified()  # marks the rules as loaded; can_fetch() refuses otherwise
        self._robots[host] = (self._clock() + ttl, rules)
        return rules

    # ---------- retries ----------

    def _request(
        self,
        method: str,
        url: str,
        *,
        body: Any = None,
        headers: dict[str, str] | None = None,
        raise_4xx: bool = True,
    ) -> httpx.Response:
        host = urlsplit(url).netloc
        for attempt in range(self.max_retries + 1):
            last_try = attempt == self.max_retries
            self._wait_turn(host)
            try:
                resp = self._http.request(method, url, json=body, headers=headers)
            except httpx.TransportError:  # timeout, connection reset, DNS...
                if last_try:
                    raise
                self._sleep(self._backoff(attempt, None))
                continue
            if resp.status_code == 429 or resp.status_code >= 500:
                if last_try:
                    resp.raise_for_status()
                self._sleep(self._backoff(attempt, resp.headers.get("Retry-After")))
                continue
            if raise_4xx:
                resp.raise_for_status()
            return resp
        raise AssertionError("unreachable")

    @staticmethod
    def _backoff(attempt: int, retry_after: str | None) -> float:
        if retry_after and retry_after.isdigit():
            return min(float(retry_after), MAX_BACKOFF_SECONDS)
        return min(2.0**attempt, MAX_BACKOFF_SECONDS)  # 1s, 2s, 4s...


@lru_cache
def get_client() -> PoliteClient:
    """One shared client per worker process, so rate limits apply across tasks."""
    return PoliteClient()
