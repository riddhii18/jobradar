# 07 · Finding thousands of companies for free

### Q: There are 10,000+ US companies. How do you cover them without a list?
I don't need a list of companies. I need a list of their **job boards**. Most companies rent their careers system from about 10 ATS vendors. Each gives the company a predictable address, and many expose a public JSON job list. JobRadar reads six:

| ATS | Board URL | API (no key) |
|---|---|---|
| Greenhouse | `boards.greenhouse.io/<co>` | `GET boards-api.greenhouse.io/v1/boards/<co>/jobs?content=true` |
| Lever | `jobs.lever.co/<co>` | `GET api.lever.co/v0/postings/<co>?mode=json` |
| Ashby | `jobs.ashbyhq.com/<co>` | `GET api.ashbyhq.com/posting-api/job-board/<co>?includeCompensation=true` |
| Workday | `<tenant>.wd5.myworkdayjobs.com/<site>` | `POST …/wday/cxs/<tenant>/<site>/jobs` (20 per page) + one detail call per new job |
| SmartRecruiters | `jobs.smartrecruiters.com/<Co>` | `GET api.smartrecruiters.com/v1/companies/<Co>/postings` + details |
| Workable | `apply.workable.com/<co>` | `GET apply.workable.com/api/v1/widget/accounts/<co>?details=true` |

`app/ats.py` turns any URL into `(ats, token)` and back. A Workday board needs three parts (tenant, data centre `wd1…wd12`, site), packed into one token: `nvidia.wd5/nvidiaexternalcareersite`.

### Q: How do you find those addresses?
Two ways, and both end in the same **discovery queue** (`discovery_candidates`):
- **Seed from Common Crawl.** Common Crawl publishes an index of every URL it crawled each month (the CDX index). The seed agent reads `collinfo.json` to find the newest crawl, then asks the index for URLs like `boards.greenhouse.io/*` or `*.myworkdayjobs.com`, page by page (`showNumPages`, then `page=0,1,…`). Every URL goes through the ATS patterns, and unique tokens are queued, at most `COMMONCRAWL_MAX_NEW` per ATS per run. It runs monthly (Beat) or from the CLI: `python -m app.cli discover-commoncrawl --ats greenhouse --limit 200`.
- **Self-growing.** Every URL any source hands us goes through the same patterns: apply links from the GitHub new-grad lists and the job APIs, links inside job text I paste with a LinkedIn link, careers URLs I paste. Unknown boards are queued with `discovered_via` = commoncrawl / github / aggregator / linkedin / manual.

### Q: Why a queue instead of adding them straight away?
Finding is cheap and checking costs a request, so they're split:
1. **Record** (no HTTP): new `(ats, token)` pairs become `pending` rows.
2. **Verify** (hourly Celery task, `DISCOVERY_VERIFY_BATCH` = 100 per batch): one API call per candidate. A live board becomes a company (tier 3, enabled). A 404 marks the candidate `rejected` **for good**, so the same dead link in tomorrow's GitHub list costs nothing. A robots.txt refusal marks it `blocked`. Timeouts and 5xx are retried up to 3 times.

One sequential task with the shared `PoliteClient` can't hammer an ATS, and a thousand Common Crawl finds drain over a few hours instead of all at once. The companies table only ever holds boards that really exist.

### Q: Isn't polling thousands of boards expensive?
They're small JSON requests with no LLM, and **tiered polling** keeps a run to the boards that matter:
- **Tier 1, every run:** watched companies, or ones with a Strong/Possible match in the last 14 days.
- **Tier 2, daily:** a job posted (or first seen after the board's first poll) in the last 30 days.
- **Tier 3, weekly:** everything else. New discoveries start here.

Tiers are recomputed after every run (`app/agents/tiers.py`). The orchestrator only fans out to boards that are **due**: their tier's interval (0 / 20 h / 6 d 20 h) has passed since `last_polled_at`. The intervals are a bit under a day and a week, so a daily schedule that fires a few minutes early still polls tier 2. Boards that fail 5 polls in a row are disabled. The run stats show `companies_polled` and `companies_not_due`.

One subtlety: on a board's first poll every job is "first seen", which says nothing about the company. So a job without a posting date only counts as activity if we first saw it at least a day after the company was added.

### Q: Workday has no description in its list. Doesn't that mean thousands of extra calls?
Only for jobs we haven't stored yet. The collector gets the ids we already know (`known`). For those it returns a "listing only" posting: title and location, no description. The Organizer saves only the fields a source actually set (`model_dump(exclude_unset=True)`), so the stored description stays. New jobs get one detail call each, capped at 40 per board per run; the rest wait for the next run. SmartRecruiters works the same way.

### Q: What about job search APIs and the GitHub lists?
They're **feeds**: one source, many companies, polled once a day (`app/agents/feeds/`):
- **GitHub new-grad lists** (SimplifyJobs/New-Grad-Positions, speedyapply/2026-SWE-College-Jobs): the raw README is parsed (an HTML table and a Markdown table). Closed rows (🔒) are skipped, "↳" means "same company as above", and tracking parameters are stripped so a job keeps one id. The list is *complete*, so a job missing from it twice is marked inactive, like a board.
- **Adzuna, Jooble, USAJobs** (free keys in `.env`; a feed without a key is skipped): searched with my resume's `search_queries` (3 a day) and my location settings. These are *search results*: a missing job just didn't match today's query, so it ages out after 21 days instead.

Feed jobs go through the same Organizer and dedupe. When the company's own board is discovered later, its ATS copy wins dedupe (priority: ATS > GitHub list > job API > pasted LinkedIn).

### Q: How big is the registry?
- **Seed list:** ~150 hand-checked Greenhouse/Lever boards.
- **GitHub lists:** the two lists I parse pointed at **416 distinct boards** on 2026-11-26 (179 Workday, 97 Greenhouse, 74 Ashby, 26 Workable, 20 Lever, 20 SmartRecruiters), 399 of them not in the seed.
- **Common Crawl:** up to 500 new candidates per ATS per monthly run. Estimate (not measured): ~70% verify, so +1,500–2,000 boards a month at the default cap, until the crawl stops turning up new ones.

So, as an **estimate**: ~550 boards after the first day, and ~2,500–3,000 after the first monthly Common Crawl run (SmartRecruiters boards excluded; see below).

### Q: How do you crawl politely?
Every request goes through one `PoliteClient` (`app/http/polite_fetch.py`):
- an identifying User-Agent (with a contact URL if configured). USAJobs requires your email as the User-Agent, so that feed overrides it per request;
- robots.txt is fetched once per host per day and checked before every URL (GET and POST). If robots.txt itself errors, I treat the host as disallowed, as RFC 9309 says;
- a per-host rate limit: at least 1 second between requests, or the robots.txt `Crawl-delay` if longer. The Common Crawl agent uses its own client at 5 seconds, because the index server is shared by everyone;
- timeouts, and retries with exponential backoff on 429/5xx, honouring `Retry-After`;
- only public, documented JSON endpoints. Workable has a newer `/api/v3/…/jobs` endpoint, but it's a paginated POST; the widget API returns everything in one GET, which is politer.

### Q: What did you do when robots.txt and an official API disagree?
I checked every host on 2026-11-26. Several documented APIs say `Disallow: /` to all crawlers: `index.commoncrawl.org` (only `collinfo.json` and info pages allowed), `data.commoncrawl.org` (its robots.txt even says the disallow "is for crawlers", and you're welcome to download), `api.adzuna.com`, `data.usajobs.gov`, and `api.smartrecruiters.com` (allows only LinkedInBot).

robots.txt is a convention for **crawlers** fetching web pages. These are documented APIs that their owners publish for programs, and two of them issue me a key under API terms. Respecting robots.txt is still my default, so I made a narrow, written exception instead of switching the check off.

`PoliteClient.ROBOTS_EXEMPT_API_HOSTS` maps each exempt host to the reason it's allowed:

| Host | Why |
|---|---|
| `api.adzuna.com` | official keyed job-search API; use is governed by Adzuna's API terms |
| `data.usajobs.gov` | official keyed USAJobs API; use is governed by its API terms |
| `index.commoncrawl.org` | Common Crawl's public CDX index API, published for programs |
| `data.commoncrawl.org` | Common Crawl data; its robots.txt comment says the disallow is for crawlers and data downloads are welcome |

Rules for the list:
- only JSON/API hosts, never HTML pages;
- a listed host skips **only** the robots.txt check. The rate limit (5 s for Common Crawl), retries and User-Agent still apply;
- adding a host is one line, with its reason, and it's an owner decision, not something the code decides.

**SmartRecruiters is deliberately not on the list.** Its robots.txt doesn't just say "no crawlers": it names the one agent it allows (LinkedInBot). That's a specific choice by the API owner, so I respect it. The collector is coded and tested, but SmartRecruiters boards are queued as `blocked` and never polled. Any other robots refusal is recorded the same quiet way: a feed's agent run says `skipped: robots.txt disallows …`.

The hard rule in my project notes still says "respect robots.txt"; the exception and its reasons live next to the allowlist, so anyone reading the code sees both.

A detail I found while testing: Python's `urllib.robotparser` applies the *first* matching rule and ignores `$`. RFC 9309 says the *longest* match wins. So Python refuses Common Crawl's `collinfo.json`, which the RFC allows. That's stricter than needed, so it's safe, but it's a known gap.

### Q: How does this compare to how LinkedIn gets jobs?
LinkedIn mostly receives jobs: employers post directly, and ATS integrations and XML feeds push jobs in. Google for Jobs crawls the web for `JobPosting` structured data. I can't get those partnerships, so I built the free equivalent: discover ATS boards and poll their public APIs.

### Q: What's not covered?
Companies on iCIMS/Taleo or fully custom sites. These are partly caught by the job APIs and GitHub lists, and for target companies by a later LLM career-page reader that only runs when the page's content hash changes.

### Q: How do you de-duplicate jobs?
Two levels. Inside a source, the key is `(source, external_id)` with a unique constraint, so re-polling a board updates rows instead of adding new ones. Across sources, each job gets `dedupe_hash = sha1(company | title | city)`, all normalised (lowercase, punctuation and "Inc"/"LLC" removed, first city only). When several jobs share a hash, the company's own ATS copy wins and the others point to it with `duplicate_of_id`; feeds hide duplicates.

### Q: How do you know a job was taken down?
If a job is missing from its board (or from a complete feed like a GitHub list) in **two polls in a row**, it's marked inactive. One miss could be a glitch on their side, and a failed poll never counts as a miss. If the job comes back, it's active again. Search-API jobs age out after 21 days unseen instead.

### Q: Where did the first ~150 companies come from?
A hand-picked list of companies known to hire new grads. Every `(ats, token)` was checked with one API call before going into `app/seed/companies.json`; ones that 404'd or had no jobs were dropped. I can paste any supported board URL in the app to add a company straight away (watched, tier 1).

### Q: How is this tested without hitting the network?
Every test runs against fixtures through a mock transport that fails on any live request. Ashby, Workday, Workable, `collinfo.json` and the GitHub list excerpts were recorded once through `PoliteClient` and trimmed. SmartRecruiters, the CDX pages, Adzuna, Jooble and USAJobs fixtures are written from their API docs: robots.txt (before the exemption decision) or a missing key meant I didn't record them, and each fixture says so. Tests also pin the allowlist: exactly those four hosts, each with a reason, and never SmartRecruiters.
