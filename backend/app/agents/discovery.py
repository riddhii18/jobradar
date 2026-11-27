"""Discovery agent: grow the company list from URLs that any source hands us.

Two steps, so finding is cheap and checking is gentle:

1. `record_urls` / `record_boards` (no HTTP): every URL goes through the ATS URL patterns
   (app/ats.py). Each `(ats, token)` that is neither a company nor already a candidate is
   saved as a `discovery_candidates` row with status "pending" and where it came from
   (`discovered_via`: commoncrawl, github, aggregator, linkedin, manual).
2. `verify_pending` (Celery task, hourly + after Common Crawl): takes a capped batch of
   pending candidates and checks each with ONE call to that ATS's API (`verify` in each
   collector module). A live board becomes a `companies` row: tier 3 (weekly, until it
   shows activity), enabled. A 404 marks the candidate rejected for good; robots.txt
   refusals mark it blocked. Requests go through the shared PoliteClient, so robots.txt and
   the per-host rate limit apply, and one sequential task can't hammer an ATS.
"""

import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.sources import VERIFIERS
from app.ats import board_url, detect_ats, workday_parts
from app.db import utcnow
from app.http.polite_fetch import PoliteClient, RobotsDisallowed, RobotsUnavailable
from app.models import Company, DiscoveryCandidate

log = logging.getLogger(__name__)

DISCOVERED_VIA = ("seed", "commoncrawl", "github", "aggregator", "manual", "linkedin")
MAX_ATTEMPTS = 3  # temporary errors (timeouts, 5xx) before a candidate is given up on
URL_IN_TEXT = re.compile(r"https?://[^\s<>\"'()\[\]{}|\\^`]+")

Board = tuple[str, str]  # (ats, token)


def urls_in_text(text: str) -> list[str]:
    """Links inside free text (e.g. the job text pasted with a LinkedIn link)."""
    return [u.rstrip(".,;:!?") for u in URL_IN_TEXT.findall(text or "")]


def boards_in_urls(urls: Iterable[str | None]) -> dict[Board, str]:
    """{(ats, token): first URL it was seen in}."""
    found: dict[Board, str] = {}
    for url in urls:
        if url and (board := detect_ats(url)):
            found.setdefault(board, url)
    return found


def record_boards(
    db: Session,
    boards: dict[Board, str],
    via: str,
    name_hints: dict[Board, str] | None = None,
    limit: int | None = None,
) -> int:
    """Queue boards we don't know yet for verification. Returns how many were new.
    The caller commits."""
    if via not in DISCOVERED_VIA:
        raise ValueError(f"unknown discovered_via {via!r}")
    if not boards:
        return 0
    known = {tuple(r) for r in db.execute(select(Company.ats, Company.ats_token))}
    known |= {
        tuple(r) for r in db.execute(select(DiscoveryCandidate.ats, DiscoveryCandidate.ats_token))
    }
    added = 0
    for (ats, token), url in boards.items():
        if limit is not None and added >= limit:
            break
        if (ats, token) in known:
            continue
        hint = (name_hints or {}).get((ats, token))
        db.add(
            DiscoveryCandidate(
                ats=ats, ats_token=token, discovered_via=via, source_url=url[:1000],
                name_hint=hint[:255] if hint else None, status="pending", attempts=0,
            )
        )  # fmt: skip
        known.add((ats, token))
        added += 1
    return added


def record_urls(
    db: Session, urls: Iterable[str | None], via: str, name_hints: dict[str, str] | None = None
) -> int:
    """URLs -> new candidates. `name_hints` maps a URL to the company name next to it."""
    urls = list(urls)
    boards = boards_in_urls(urls)
    hints: dict[Board, str] = {}
    for url, name in (name_hints or {}).items():
        if board := detect_ats(url):
            hints.setdefault(board, name)
    return record_boards(db, boards, via, hints)


def display_name(ats: str, token: str) -> str:
    """A readable name when the API gives none: 'scale-ai' -> 'Scale Ai'."""
    base = workday_parts(token)[0] if ats == "workday" else token
    return re.sub(r"[-_.]+", " ", base).strip().title() or token


@dataclass
class VerifyStats:
    checked: int = 0
    verified: int = 0
    rejected: int = 0
    blocked: int = 0
    errors: int = 0
    added: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, int]:
        return {k: v for k, v in self.__dict__.items() if k != "added"}


def verify_candidate(
    db: Session, client: PoliteClient, cand: DiscoveryCandidate, now: datetime
) -> str:
    """Check one candidate with one API call. Returns its new status. The caller commits."""
    cand.checked_at = now
    cand.attempts += 1
    verifier = VERIFIERS.get(cand.ats)
    try:
        if verifier is None:
            raise ValueError(f"no collector for {cand.ats}")
        name = verifier(client, cand.ats_token)
    except RobotsUnavailable as exc:  # robots.txt itself failed (e.g. 429): try again later
        name, cand.error = None, f"robots.txt unavailable for {exc}"[:2000]
    except RobotsDisallowed as exc:
        cand.status, cand.error = "blocked", f"robots.txt disallows {exc}"[:2000]
        return cand.status
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        if 400 <= code < 500 and code != 429:  # the API says: no such board
            cand.status, cand.error = "rejected", f"HTTP {code}"
            return cand.status
        name, cand.error = None, f"HTTP {code}"
    except Exception as exc:  # timeouts, bad JSON...: retry on a later batch
        name, cand.error = None, f"{type(exc).__name__}: {exc}"[:2000]
    else:
        if name is None:
            cand.status, cand.error = "rejected", "not a job board"
            return cand.status

    if name is None:  # a temporary error
        if cand.attempts >= MAX_ATTEMPTS:
            cand.status = "rejected"
        return cand.status

    company = db.scalar(
        select(Company).where(Company.ats == cand.ats, Company.ats_token == cand.ats_token)
    )
    if company is None:
        company = Company(
            name=(name or cand.name_hint or display_name(cand.ats, cand.ats_token))[:255],
            ats=cand.ats,
            ats_token=cand.ats_token,
            careers_url=board_url(cand.ats, cand.ats_token),
            discovered_via=cand.discovered_via,
            tier=3,  # quiet until it shows activity; tiers are recomputed after each run
            watch=False,
            enabled=True,
            consecutive_failures=0,
        )
        db.add(company)
        db.flush()
    cand.status, cand.error, cand.company_id = "verified", None, company.id
    return cand.status


def verify_pending(db: Session, client: PoliteClient, limit: int) -> VerifyStats:
    """Verify up to `limit` pending candidates, oldest first, committing after each."""
    stats = VerifyStats()
    pending = db.scalars(
        select(DiscoveryCandidate)
        .where(DiscoveryCandidate.status == "pending")
        .order_by(DiscoveryCandidate.id)
        .limit(limit)
    ).all()
    for cand in pending:
        status = verify_candidate(db, client, cand, utcnow())
        db.commit()
        stats.checked += 1
        if status == "verified":
            stats.verified += 1
            stats.added.append(f"{cand.ats}:{cand.ats_token}")
        elif status == "rejected":
            stats.rejected += 1
        elif status == "blocked":
            stats.blocked += 1
        else:
            stats.errors += 1
    if pending:
        log.info("discovery: %s", stats.as_dict())
    return stats
