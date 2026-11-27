"""Recognise ATS job-board URLs: careers URL -> (ats, token).

  https://boards.greenhouse.io/stripe                     -> ("greenhouse", "stripe")
  https://job-boards.greenhouse.io/figma/jobs/1           -> ("greenhouse", "figma")
  https://boards.greenhouse.io/embed/job_board?for=acme   -> ("greenhouse", "acme")
  https://jobs.lever.co/palantir/abc-123                  -> ("lever", "palantir")
  https://jobs.ashbyhq.com/ramp/34413f8d-...              -> ("ashby", "ramp")
  https://nvidia.wd5.myworkdayjobs.com/en-US/NVIDIAExternalCareerSite/job/...
      -> ("workday", "nvidia.wd5/nvidiaexternalcareersite")
  https://jobs.smartrecruiters.com/Visa/744000012345      -> ("smartrecruiters", "Visa")
  https://apply.workable.com/huggingface/j/81B46579FE     -> ("workable", "huggingface")

Discovery (app/agents/discovery.py) runs every URL from every source through this, so the
company list grows by itself. Tokens are lower-cased (those APIs ignore case), except
SmartRecruiters company ids, which are kept as written.

A Workday board needs three parts: the tenant, its data-centre number (wd1..wd12) and the
career site name. They are packed into one token: "tenant.wdN/site".
"""

import re
from urllib.parse import parse_qs, unquote, urlsplit

GREENHOUSE_HOSTS = {"boards.greenhouse.io", "job-boards.greenhouse.io"}
LEVER_HOSTS = {"jobs.lever.co"}
ASHBY_HOSTS = {"jobs.ashbyhq.com"}
SMARTRECRUITERS_HOSTS = {"jobs.smartrecruiters.com", "careers.smartrecruiters.com"}
WORKABLE_HOSTS = {"apply.workable.com"}

TOKEN = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,99}$", re.IGNORECASE)
FILE_LIKE = re.compile(r"\.(txt|xml|ico|png|jpe?g|svg|gif|js|css|json|html?|php)$", re.IGNORECASE)
WORKDAY_HOST = re.compile(r"^([a-z0-9-]+)\.(wd\d{1,2})\.(myworkdayjobs|myworkdaysite)\.com$")
LOCALE = re.compile(r"^[a-z]{2}-[a-z]{2}$", re.IGNORECASE)  # "en-US" path prefix
# Path words that are never a board name (shared pages on the ATS host).
NOT_A_TOKEN = {"embed", "j", "api", "wday", "jobs", "job", "careers", "search", "login", "static"}
# Workday career sites are often called "Careers" or "External", so only these are excluded.
WORKDAY_NOT_SITE = {"wday", "job", "login", "static"}
# Old-style Workable career sites: <account>.workable.com (but not these hosts).
WORKABLE_NON_ACCOUNTS = {"apply", "www", "jobs", "help", "resources", "api"}

ATS_NAMES = ("greenhouse", "lever", "ashby", "workday", "smartrecruiters", "workable")


def _workday(host: str, segments: list[str]) -> str | None:
    match = WORKDAY_HOST.match(host)
    if not match:
        return None
    tenant, dc, domain = match.groups()
    if domain == "myworkdaysite":  # .../recruiting/<tenant>/<site>/...
        if segments[:1] != ["recruiting"] or len(segments) < 3:
            return None
        site = segments[2]
    else:
        if segments[:3] and segments[0] == "wday":  # the API itself: /wday/cxs/<tenant>/<site>
            site = segments[3] if len(segments) > 3 else ""
        else:
            rest = segments[1:] if segments and LOCALE.match(segments[0]) else segments
            site = rest[0] if rest else ""
    if not site or site.lower() in WORKDAY_NOT_SITE or not TOKEN.match(site):
        return None
    return f"{tenant}.{dc}/{site.lower()}"


def detect_ats(url: str) -> tuple[str, str] | None:
    url = url.strip()
    if "://" not in url:
        url = "https://" + url
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
    except ValueError:  # e.g. a malformed IPv6 host in scraped text
        return None
    segments = [unquote(s) for s in parts.path.split("/") if s]
    first = segments[0] if segments else ""

    if host in GREENHOUSE_HOSTS:
        if first == "embed":
            first = (parse_qs(parts.query).get("for") or [""])[0]
        ats, token = "greenhouse", first
    elif host in LEVER_HOSTS:
        ats, token = "lever", first
    elif host in ASHBY_HOSTS:
        ats, token = "ashby", first
    elif host in SMARTRECRUITERS_HOSTS:
        if not TOKEN.match(first) or first.lower() in NOT_A_TOKEN:
            return None
        return "smartrecruiters", first  # company ids keep their case
    elif host in WORKABLE_HOSTS:
        ats, token = "workable", first
    elif host.endswith(".workable.com") and host.count(".") == 2:
        ats, token = "workable", host.split(".")[0]
        if token in WORKABLE_NON_ACCOUNTS:
            return None
    elif workday := _workday(host, segments):
        return "workday", workday
    else:
        return None

    token = token.lower()
    if token in NOT_A_TOKEN or not TOKEN.match(token) or FILE_LIKE.search(token):
        return None  # e.g. boards.greenhouse.io/robots.txt
    return ats, token


def workday_parts(token: str) -> tuple[str, str, str]:
    """'nvidia.wd5/nvidiaexternalcareersite' -> ('nvidia', 'wd5', 'nvidiaexternalcareersite')."""
    host_part, site = token.split("/", 1)
    tenant, dc = host_part.split(".", 1)
    return tenant, dc, site


def board_url(ats: str, token: str) -> str:
    """The public careers page for a board (shown in the app, never scraped)."""
    if ats == "greenhouse":
        return f"https://job-boards.greenhouse.io/{token}"
    if ats == "lever":
        return f"https://jobs.lever.co/{token}"
    if ats == "ashby":
        return f"https://jobs.ashbyhq.com/{token}"
    if ats == "workday":
        tenant, dc, site = workday_parts(token)
        return f"https://{tenant}.{dc}.myworkdayjobs.com/{site}"
    if ats == "smartrecruiters":
        return f"https://jobs.smartrecruiters.com/{token}"
    if ats == "workable":
        return f"https://apply.workable.com/{token}"
    raise ValueError(f"unknown ATS {ats!r}")
