"""LinkedIn Alert Reader agent: job-alert emails in a second Gmail inbox -> jobs.

How the emails get there (docs/linkedin-alerts.md): LinkedIn sends its job alerts to my
main Gmail; a Gmail filter forwards them to a second Gmail used only for this. The app
reads that second inbox over IMAP with an app password I created. It never logs in to
LinkedIn, and it never opens the job links in the emails: everything comes from the email.

Each run:
1. Search the folder for UNSEEN messages from the alert senders (LINKEDIN_ALERT_SENDERS).
2. Parse each email's HTML job cards: title, company, location, LinkedIn job id.
3. Save new job ids as `source=linkedin_alert` jobs (ids already stored are skipped). The
   email has no description, so the job keeps a short snippet (`snippet_only`) and is
   scored provisionally until I paste the full text on its LinkedIn to-do card.
4. Mark the messages seen, after the jobs are committed (a crash in between only means
   the email is read again next run, and its ids are skipped).
Alert jobs that were never matched to a company board age out after ALERT_MAX_AGE.
"""

import email
import imaplib
import logging
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from email.message import Message
from email.utils import parseaddr
from html.parser import HTMLParser
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.organizer import (
    LINKEDIN_SOURCES,
    apply_fields,
    normalize_company,
    resolve_duplicates,
)
from app.config import get_settings
from app.db import ensure_utc
from app.models import Company, Job

log = logging.getLogger(__name__)

SOURCE = "linkedin_alert"
ALERT_MAX_AGE = timedelta(days=30)
JOB_LINK = re.compile(r"linkedin\.com/(?:comm/)?jobs/view/(?:[^/?\s\"]*?-)?(\d{6,})")
# Lines in a job card that are badges, not the company or location.
NOISE = re.compile(
    r"^(easy apply|promoted|actively recruiting|be an early applicant|view job|apply now|"
    r"new|\d+ (?:school )?alumni?.*|\d+ connections?.*|\d+ applicants?.*|\d+ \w+ ago|"
    r"\$[\d,.]+.*|see all jobs.*|unsubscribe.*|.*jobs? match your preferences.*)$",
    re.IGNORECASE,
)


@dataclass
class AlertJob:
    job_id: str
    title: str
    company: str
    location: str | None = None
    extras: list[str] = field(default_factory=list)  # e.g. "Easy Apply", a salary line

    def snippet(self) -> str:
        where = f" ({self.location})" if self.location else ""
        lines = [f"{self.title} at {self.company}{where}."]
        lines += self.extras
        lines.append("From a LinkedIn job alert: the full description isn't available yet.")
        return "\n".join(lines)


# ---------- parsing ----------


class _CardParser(HTMLParser):
    """Turns the email HTML into a flat list of ("link", job_id, text) and ("text", text)
    tokens, in reading order. Script/style content is skipped."""

    SKIP = {"script", "style", "head", "title"}
    BLOCK = {"p", "div", "td", "tr", "br", "li", "table", "h1", "h2", "h3", "h4", "span"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tokens: list[tuple[str, ...]] = []
        self._skip = 0
        self._link: str | None = None  # job id of the <a> we are inside, if any
        self._buf: list[str] = []

    def _flush(self) -> None:
        text = re.sub(r"\s+", " ", "".join(self._buf)).strip()
        self._buf = []
        if not text:
            return
        if self._link:
            self.tokens.append(("link", self._link, text))
        else:
            self.tokens.append(("text", text))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.SKIP:
            self._skip += 1
        elif tag == "a":
            self._flush()
            match = JOB_LINK.search(dict(attrs).get("href") or "")
            self._link = match.group(1) if match else None
        elif tag in self.BLOCK:
            self._flush()

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag == "a":
            self._flush()
            self._link = None
        elif tag in self.BLOCK:
            self._flush()

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self._buf.append(data)


def _card_details(texts: list[str]) -> tuple[str | None, str | None, list[str]]:
    """The text lines after a job title -> (company, location, extras).

    LinkedIn shows either "Company · Location" on one line or the two on separate lines.
    """
    extras = [t for t in texts if NOISE.match(t) and t.lower() not in ("view job", "new")]
    lines = [t for t in texts if not NOISE.match(t)]
    if not lines:
        return None, None, extras
    if "·" in lines[0]:
        company, _, location = (p.strip() for p in lines[0].partition("·"))
        return company or None, location or None, extras
    return lines[0], (lines[1] if len(lines) > 1 else None), extras


def parse_alert_html(html: str) -> list[AlertJob]:
    """Job cards in one alert email. Each card = the first link to /jobs/view/<id> with
    text (the title), then the text lines up to the next job's link."""
    parser = _CardParser()
    parser.feed(html)
    parser.close()
    tokens = parser.tokens
    jobs: dict[str, AlertJob] = {}
    i = 0
    while i < len(tokens):
        token = tokens[i]
        i += 1
        if token[0] != "link" or token[1] in jobs or NOISE.match(token[2]):
            continue
        job_id, title = token[1], token[2]
        texts: list[str] = []
        while i < len(tokens) and len(texts) < 6:
            nxt = tokens[i]
            if nxt[0] == "link" and nxt[1] != job_id:
                break  # the next card starts
            i += 1
            if nxt[0] == "text":
                texts.append(nxt[1])
        company, location, extras = _card_details(texts)
        if company:
            jobs[job_id] = AlertJob(job_id, title[:500], company[:255], location, extras[:3])
    return list(jobs.values())


def html_part(message: Message) -> str | None:
    for part in message.walk():
        if part.get_content_type() == "text/html":
            payload = part.get_payload(decode=True)
            if isinstance(payload, bytes):
                charset = part.get_content_charset() or "utf-8"
                return payload.decode(charset, errors="replace")
    return None


def sender(message: Message) -> str:
    return parseaddr(message.get("From", ""))[1].lower()


def parse_alert_email(raw: bytes, senders: set[str]) -> list[AlertJob]:
    """One raw email -> its job cards. Emails from other senders yield nothing."""
    message = email.message_from_bytes(raw)
    if sender(message) not in senders:
        return []
    html = html_part(message)
    return parse_alert_html(html) if html else []


# ---------- the mailbox ----------


class Mailbox(Protocol):
    def unseen_from(self, senders: Iterable[str]) -> list[bytes]: ...
    def fetch(self, uid: bytes) -> bytes: ...
    def mark_seen(self, uids: list[bytes]) -> None: ...
    def close(self) -> None: ...


class ImapMailbox:
    """The second Gmail over IMAP (SSL). Read-only apart from setting the \\Seen flag."""

    def __init__(self, host: str, port: int, user: str, password: str, folder: str) -> None:
        self.imap = imaplib.IMAP4_SSL(host, port, timeout=30)
        self.imap.login(user, password)
        status, _ = self.imap.select(f'"{folder}"')
        if status != "OK":
            raise RuntimeError(f"IMAP folder {folder!r} not found")

    def unseen_from(self, senders: Iterable[str]) -> list[bytes]:
        uids: list[bytes] = []
        for address in senders:
            status, data = self.imap.uid("SEARCH", "UNSEEN", "FROM", f'"{address}"')
            if status == "OK" and data and data[0]:
                uids += [u for u in data[0].split() if u not in uids]
        return uids

    def fetch(self, uid: bytes) -> bytes:
        # BODY.PEEK reads without setting \\Seen; we mark seen only after saving.
        status, data = self.imap.uid("FETCH", uid, "(BODY.PEEK[])")
        if status != "OK" or not data or not isinstance(data[0], tuple):
            raise RuntimeError(f"IMAP fetch of {uid!r} failed")
        return data[0][1]

    def mark_seen(self, uids: list[bytes]) -> None:
        if uids:
            self.imap.uid("STORE", b",".join(uids), "+FLAGS", "(\\Seen)")

    def close(self) -> None:
        try:
            self.imap.close()
        finally:
            self.imap.logout()


def open_mailbox() -> ImapMailbox:
    s = get_settings()
    assert s.imap_app_password is not None
    return ImapMailbox(
        s.imap_host, s.imap_port, s.imap_user, s.imap_app_password.get_secret_value(),
        s.imap_folder,
    )  # fmt: skip


# ---------- saving ----------


@dataclass
class AlertResult:
    emails: int = 0
    cards: int = 0
    new: int = 0
    known: int = 0
    deactivated: int = 0
    unreadable: int = 0  # emails that failed to parse (logged, still marked seen)

    def as_dict(self) -> dict[str, int]:
        return asdict(self)


def save_alert_jobs(db: Session, cards: list[AlertJob], now: datetime) -> tuple[int, int]:
    """Save new cards as linkedin_alert jobs. Returns (new, already known). Caller commits."""
    ids = list({c.job_id for c in cards})
    query = select(Job.external_id).where(
        Job.source.in_(LINKEDIN_SOURCES), Job.external_id.in_(ids)
    )
    known = set(db.scalars(query))
    companies = {normalize_company(c.name): c for c in db.scalars(select(Company))}
    new = skipped = 0
    added: list[Job] = []
    for card in cards:
        if card.job_id in known:
            skipped += 1
            continue
        known.add(card.job_id)
        company = companies.get(normalize_company(card.company))
        job = Job(
            source=SOURCE,
            external_id=card.job_id,
            company_id=company.id if company else None,
            first_seen_at=now,
            last_seen_at=now,
            active=True,
            missed_polls=0,
            snippet_only=True,
            resolution="pending",
            description="",
        )
        apply_fields(
            job,
            {
                "company_name": card.company,
                "title": card.title,
                "location": card.location,
                "description": card.snippet(),
                # Canonical link without tracking parameters. Stored, never fetched.
                "apply_url": f"https://www.linkedin.com/jobs/view/{card.job_id}/",
            },
        )
        db.add(job)
        added.append(job)
        new += 1
    db.flush()
    for hash_ in {j.dedupe_hash for j in added}:  # an exact copy of a board posting
        resolve_duplicates(db, hash_)
    return new, skipped


def expire_old(db: Session, now: datetime) -> int:
    """Alert jobs that never matched a board and are older than ALERT_MAX_AGE go inactive."""
    cutoff = now - ALERT_MAX_AGE
    count = 0
    for job in db.scalars(select(Job).where(Job.source == SOURCE, Job.active)):
        if ensure_utc(job.first_seen_at) < cutoff and job.resolution != "matched":
            job.active = False
            count += 1
    return count


def read_alerts(db: Session, mailbox: Mailbox, now: datetime, limit: int) -> AlertResult:
    """Steps 1-4 above. Commits."""
    senders = get_settings().alert_senders()
    result = AlertResult()
    uids = mailbox.unseen_from(sorted(senders))[:limit]
    cards: list[AlertJob] = []
    for uid in uids:
        result.emails += 1
        try:
            found = parse_alert_email(mailbox.fetch(uid), senders)
        except Exception as exc:  # one odd email must not stop the others
            log.warning("alert email %r unreadable: %r", uid, exc)
            result.unreadable += 1
            continue
        cards += found
    result.cards = len(cards)
    result.new, result.known = save_alert_jobs(db, cards, now)
    result.deactivated = expire_old(db, now)
    db.commit()
    mailbox.mark_seen(uids)
    return result
