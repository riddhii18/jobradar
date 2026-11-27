# Plan: JobRadar, a scheduled multi-agent job finder driven by your resume

## Context
The user (graduating May 2027) wants a personal app, usable on their iPhone, that:
- reads their **master resume** and works out which jobs fit it: their real experience level, target roles, and related roles the AI thinks they could do (not "new grad only"),
- **runs on a schedule they set** on a **free cloud server**, so it doesn't depend on their PC,
- finds jobs from a **self-growing list of company job boards**, free job APIs, new-grad GitHub lists, and **LinkedIn**: links they share and alert emails. LinkedIn is never logged into or scraped,
- ranks jobs with an explainable, feedback-driven matching pipeline,
- includes an **Interview Prep tab** with Q&A explaining every design choice.

Applying (Apply agent) is **phase 2**. Resume tailoring is **phase 3**. The project is meant to double as a strong interview portfolio piece, in a public GitHub repo.

## Decisions (locked)
| Area | Choice |
|---|---|
| Language | Python 3.12 |
| Backend API | FastAPI + Pydantic + SQLAlchemy 2 + Alembic |
| Workers / agents | Celery workers, Redis broker, Celery Beat for schedules (schedules stored in DB) |
| Database | PostgreSQL 16 + pgvector + built-in full-text search |
| Embeddings / reranker | sentence-transformers `bge-small-en-v1.5`, `bge-reranker-base`, both local CPU |
| LLM | LiteLLM adapter → free tier (Gemini/Groq) primary, Ollama + Qwen on the VM as fallback, paid Qwen via OpenRouter optional. Monthly spend cap; calls paced to the free tier's rate limit (`LLM_MIN_INTERVAL_SECONDS`). |
| Fetching | httpx (sync client; parallelism comes from Celery tasks) via a polite client (robots.txt, per-host rate limit, retries), Playwright (Python, headless Chromium in the worker image) for custom careers pages |
| Phase 2 agent | LangGraph, with a human-approval interrupt before submit |
| Frontend | React + Vite + TypeScript PWA (Tailwind, shadcn/ui), installable from iOS Safari, web push (VAPID, `pywebpush`) |
| Hosting | **Now: laptop mode** (Docker Desktop on the owner's laptop, http://localhost only, `BIND_ADDRESS=127.0.0.1`; see `docs/run-locally.md`). Ready for later: Oracle Cloud Always Free ARM VM, Docker Compose, Caddy (HTTPS), DuckDNS domain (`docs/deploy-oracle.md`). Phone access is postponed. |
| Auth | **Laptop mode: no login** (`LOGIN_REQUIRED=false`, only with `BIND_ADDRESS=127.0.0.1`), protected by a Host allowlist (DNS rebinding) and cross-site write blocking (`app/local_guard.py`). Server mode: single user, email + strong password (argon2), long-lived HTTP-only session cookie |
| LinkedIn | Share → Apple Shortcut → API (link + pasted text), and LinkedIn alerts forwarded to a second Gmail, read over IMAP with an app password the user configures |
| Job types | Full-time only |
| Matching mode default | Balanced (stretch up to +2 years, ~10 exploration picks per run) |
| Repo | Public GitHub. Secrets only in `.env` on the server; `.env.example` committed |

## Architecture
```
iPhone PWA + Apple Shortcut ──HTTPS──► Caddy ──► FastAPI ──► Postgres (+pgvector, FTS)
                                                   │
                                                   ▼ tasks
                         Celery Beat (clock) ──► Redis (queue) ──► Celery workers (agents)
                                                                     │
                                       LiteLLM ──► free API │ Ollama+Qwen (local)
Outside: Greenhouse/Lever/... APIs · Adzuna/Jooble/USAJobs · GitHub lists · Common Crawl · 2nd Gmail (IMAP)
```
**Agents (Celery tasks, one queue each):** Resume Reader · LinkedIn Link Reader · Job-Board Collectors · Job API Collectors · Company Finder (Common Crawl seed + self-growing discovery) · Organizer/Dedupe · Job Resolver (LinkedIn → company ATS) · Matcher · Notifier (web push) · Career-Page Reader · Alert Reader · Apply Agent (phase 2, LangGraph).

## Matching pipeline
1. **Deal-breakers.** Set in the setup wizard (pre-filled from the resume) and editable in Settings. Each rule is hard (hide) or soft (lower the score). Level comes from the resume's real experience: jobs asking up to +N more years are kept and labelled Stretch (N by mode: Focused 0, Balanced 2, Explore 3); clearly senior titles (Staff, Principal, Director, VP, Head of) and postings asking ≥ experience + N + 1 years are hidden. Also job type, location/remote, visa (keep jobs that don't mention it, by default), excluded companies and keywords. Hidden jobs keep their reason, and a "Show hidden" toggle lists them. Saving re-checks existing jobs.
2. **Hybrid retrieval** keeps the top ~200: 0.35 × Postgres full-text rank (keywords) + 0.45 × pgvector cosine (meaning) + 0.20 × skill overlap (hand-made synonym dictionary, extended with O*NET software aliases; the hand-made one wins conflicts).
3. **Reranker** (`bge-reranker`) reads the resume and job together and keeps the top ~50. ~40 slots go to the top ranks and ~10 are **exploration picks** (related roles or lower-ranked jobs); Focused 45+5, Balanced 40+10, Explore 30+20.
4. **LLM judge** with structured JSON (validated by Pydantic): score 0–100, level fit, matched/missing skills, 2–4 reasons, and an `ai_pick` flag. Cached per (resume version, job dedupe hash). When the monthly spend cap is hit, judging stops and jobs keep their retrieval/rerank scores.
5. **Final score** = 50% AI + 30% retrieval/rerank + 10% freshness + 10% taste. Missing parts (no AI score, no embedding) are left out and the other weights renormalised. Labels: Strong (75+), Possible (55–74), Stretch, AI pick, Hidden. Weights live in Settings.
6. Every stage is an `agent_runs` row, and the funnel counts (fetched → passed filters → retrieved → reranked → judged → strong/possible) go into the run's stats.

**Taste profile:** embeddings of 👍 jobs are grouped into up to 3 interest clusters (k-means, k grows with the number of likes), with recent ratings counting more. The 👎 centre is built only from "not interested in this field" dislikes. Other dislike reasons adjust their own rule (level, company, location). With no ratings yet, the resume embedding is the starting point, blended out over the first ~20 likes. Company and work-mode preference counters add small boosts. After 50 ratings (`LEARN_MIN_RATINGS`), a logistic regression learns the blend weights (M9, below). The app suggests new target roles when the user 👍 several AI picks in the same role.

**Role knowledge:** the LLM's own knowledge (in-context), plus an O*NET 31.0 extract (CC BY 4.0, `app/taxonomy/data/onet_tech.json`, rebuilt by `backend/scripts/build_taxonomy.py`: 38 tech occupations, alternate titles, related occupations, "Hot Technology" software), plus skill/title patterns learned from the collected postings. No fine-tuning. Titles map to an occupation (seniority stripped, longest known title wins, a short hand-made list as override); exploration picks use "same occupation as a related role" after exact title words; suggested roles group by occupation. ESCO is left out: reusable with attribution, but only downloadable through an interactive portal form.

## Company registry (free coverage of thousands of companies)
- **ATS collectors:** Greenhouse, Lever, Ashby, Workday (paginated POST + detail calls only for new postings, capped per board per run), SmartRecruiters (same pattern), Workable (widget API). `app/ats.py` maps URLs ↔ `(ats, token)`; a Workday token is `tenant.wdN/site`.
- **Discovery queue** (`discovery_candidates`, migration 0005): URLs → `(ats, token)` → `pending` rows (no HTTP). An hourly task verifies a batch (`DISCOVERY_VERIFY_BATCH`) with one API call each: live → company (tier 3, enabled, `discovered_via` kept); 404 → `rejected` for good; robots.txt refusal → `blocked`; temporary errors retried 3 times.
- **Seed:** the Common Crawl CDX index (newest crawl from `collinfo.json`; `showNumPages`, then pages) for `boards.greenhouse.io`, `job-boards.greenhouse.io`, `jobs.lever.co`, `jobs.ashbyhq.com`, `*.myworkdayjobs.com`, `jobs.smartrecruiters.com`, `apply.workable.com`. Up to `COMMONCRAWL_MAX_NEW` new candidates per ATS per run, monthly (Beat) or `python -m app.cli discover-commoncrawl`.
- **Self-growing:** every URL from any source goes through the ATS URL patterns: GitHub list and job-API apply links, links in pasted LinkedIn text, pasted careers URLs.
- **Feeds** (daily): GitHub new-grad lists (SimplifyJobs, speedyapply; complete lists, so missing rows count as missed polls) and Adzuna/Jooble/USAJobs (free keys; skipped without one; searched with the resume's `search_queries` and location settings; search results age out after 21 days).
- **Tiered polling:** Tier 1 (watched, or a Strong/Possible match in 14 days) every run, Tier 2 (a job posted in 30 days) daily, Tier 3 weekly. Recomputed after every run; the orchestrator only polls boards whose tier interval has passed since `last_polled_at`. Boards that fail 5 polls in a row are disabled. Requests are rate-limited per host and respect robots.txt.
- **robots.txt vs official APIs** (owner decision, 2026-11-26): `PoliteClient.ROBOTS_EXEMPT_API_HOSTS` lists documented JSON/API hosts whose robots.txt targets crawlers, each with a written reason: `api.adzuna.com` and `data.usajobs.gov` (official keyed APIs under their terms), `index.commoncrawl.org` and `data.commoncrawl.org` (public index/data API; their robots.txt welcomes data downloads). Listed hosts skip only the robots.txt check; rate limits still apply; never HTML pages. `api.smartrecruiters.com` stays robots-blocked (its robots.txt allows only LinkedInBot): coded and tested, skipped at runtime with reason "robots". Every other host follows robots.txt. A robots.txt that can't be fetched (429/5xx/timeout) counts as "disallow" for 10 minutes, not the 24 h cache. All Workday tenants (`*.myworkdayjobs.com`) share one rate-limit turn per worker process, because they sit behind one front door that throttles per IP (M9 Docker check).

## LinkedIn handling
- The app never takes credentials, never logs in, and never fetches LinkedIn pages.
- **MVP:** Apple Shortcut "Share → JobRadar" posts the link plus the copied job text (`POST /api/linkedin`, bearer token from `python -m app.cli create-api-token`). The server only parses the job id from the link; the LLM extracts title, company, location and requirements into `source=linkedin_manual`. See `docs/apple-shortcut.md`.
- **Alert Reader (M8):** LinkedIn alert emails are forwarded by a Gmail filter to a second Gmail, read over IMAP (SSL, app password, `IMAP_*` in `.env`; skipped when unset) on every "all" run. Unseen messages from `LINKEDIN_ALERT_SENDERS` are parsed with the stdlib `HTMLParser` (job link → title, then "Company · Location" or two lines), saved as `source=linkedin_alert` with a short snippet (`snippet_only`), known LinkedIn ids skipped, and marked seen only after the commit. Unmatched alert jobs expire after 30 days. Setup: `docs/linkedin-alerts.md`.
- **Job Resolver (M8):** first stage of matching on every run (and right after a pasted link). Company by normalised name (missing → any ATS board that other jobs of that company link to goes to the discovery queue); title similarity with `difflib` (plain and word-sorted, threshold 0.88) against the company's active ATS/career-page jobs, plus a location compatibility check. Matched → `resolution=matched`, `resolved_job_id` → ATS job; the feed and matcher skip the LinkedIn copy (a separate column, because the Organizer recomputes `duplicate_of_id` from exact hashes). Not matched → `linkedin_only`, re-checked every run; a match whose ATS job went inactive is re-opened.
- **LinkedIn to-do tab (M8):** `linkedin_only` jobs, best score first (they are always scored, even outside the retrieval top-K). Easy-Apply helpers: facts (sponsorship, start date from the graduation date, years, relocation) computed from settings and profile; a "why I'm a fit" blurb and skill years from the LLM (`EasyApplyLLM`, cached per resume version + job in `linkedin_helpers`, generated on first use). "Open on LinkedIn" (tapped by me), "Mark applied", and "paste full description" (stored as-is; the snippet's judgement and helpers are dropped and the job is re-scored by `pipeline.score_one`). LinkedIn is never automated.

## Interview Prep tab
- Content lives in the repo as `docs/interview/*.md`, one file per topic: architecture, why-this-not-that, matching pipeline, taste profile, role knowledge, company registry, LinkedIn/ethics, scaling and trade-offs.
- The app shows it on an **Interview** tab (react-markdown, searchable, collapsible Q&A). I keep these files updated as we discuss more, and they're visible on the phone.
- The first version is filled from everything discussed so far: the architecture explanation, the "why X not Y" table, the matching funnel, the taste profile, learning without fine-tuning, the queue vs LangGraph/CrewAI choice, the LLM choice, hosting, and the LinkedIn approach.

## Repo layout
```
jobradar/
  docker-compose.yml  docker-compose.dev.yml  Caddyfile  .env.example
  backend/
    app/main.py  app/api/ (auth, resume, jobs, linkedin, settings, schedules, runs, feedback)
    app/models/ (SQLAlchemy)  app/schemas/ (Pydantic)  alembic/
    app/llm/ (litellm adapter, prompts, spend cap)
    app/agents/ (resume_reader, linkedin_reader, sources/greenhouse.py, sources/lever.py,
                organizer, matcher/{filters,retrieval,rerank,judge,taste,final}.py, notifier)
    app/worker.py (Celery app, queues, Beat schedule loader from DB)
    app/taxonomy/ (O*NET/ESCO loaders, skill synonyms)
    tests/ + tests/fixtures/
  frontend/  (Vite React PWA: Feed, Job detail, LinkedIn submit, Setup wizard, Profile,
              Settings, Schedules, Runs, Interview)
  docs/interview/*.md  docs/architecture.md
```

## Data model (core tables)
- `users`, `resumes` (version, file, parsed_profile JSON, overrides, embedding)
- `settings` (deal-breakers JSON, mode, weights)
- `companies` (ats, token, tier, discovered_via, poll stats)
- `jobs` (source, external_id, dedupe_hash, duplicate_of_id, fields, description, apply_url, ats_type, missed_polls, embedding, tsvector)
- `matches` (resume_version, job_id, filter result/reason, retrieval, rerank, llm JSON, final_score, label)
- `feedback` (job_id, thumb, reason, created_at)
- `job_status` (saved / applied / hidden)
- `schedules`, `runs`, `agent_runs`, `llm_calls` (tokens, cost, provider, latency)
- M8: `linkedin_helpers` (cached Easy-Apply text), `push_subscriptions`; jobs gain `resolution`, `resolved_job_id`, `snippet_only`; companies `page_hash`; matches `notified_at`; settings `notifications`
- M9: `ranking_models` (coefficients, means/stds, metrics, hand vs learned weights, accepted + reason), `eval_runs`; matches gain `keyword_score`, `semantic_score`, `skill_score`; feedback `signals`; settings `use_learned_weights`

## Build order (milestones; MVP = M1–M5)
- **M1 Foundation:** repo, Docker Compose (Postgres + pgvector, Redis, API, worker, beat), Alembic, auth, CI (GitHub Actions running ruff + pytest), `.env.example`
- **M2 Resume:** upload PDF/DOCX → LLM structured profile (experience, skills, target and related roles) → setup wizard (deal-breakers, mode) → embedding
- **M3 Jobs in:** Greenhouse + Lever collectors on a seeded list of ~200 companies → Organizer/Dedupe → LinkedIn link + pasted text endpoint → Apple Shortcut instructions
- **M4 Matching:** filters → hybrid retrieval → reranker → LLM judge with exploration slots → final score; 👍/👎 with reasons → taste profile
- **M5 App:** React PWA (feed with labels and reasons, job detail, LinkedIn submit, Settings, Schedules with Run now, Runs dashboard, **Interview tab**), installable on iPhone; schedules in DB driving Celery Beat
- **M6 Deploy:** Oracle VM, Docker Compose, Caddy + DuckDNS HTTPS, backups (nightly `pg_dump`), Ollama + Qwen fallback (`qwen2.5:3b` in the optional `llm` profile: 7B is too slow on 4 ARM cores), login rate limit, API docs off in production. Runbook: `docs/deploy-oracle.md`
- **M7 Coverage:** Ashby, Workday, SmartRecruiters, Workable; discovery queue; Common Crawl seed; self-growing discovery; tiered polling; Adzuna/Jooble/USAJobs; GitHub lists; O*NET extract (ESCO documented, not shipped)
- **M8 LinkedIn alerts + resolver + to-do tab; web push; Career-Page Reader (Playwright + hash diff)** (migration 0006):
  - Web push: VAPID keys from `python -m app.cli generate-vapid` (in `.env`, never committed), `push_subscriptions` (endpoints limited to the known push services), subscribe/unsubscribe/test API, `push-sw.js` imported into the Workbox service worker (push + click-to-open). The Notifier is the last stage of a run: "N new strong matches" (Possible optional), each match announced once (`matches.notified_at`), quiet hours in my time zone hold it for the next run, 404/410 subscriptions deleted. iPhone needs iOS 16.4+ and the app on the Home Screen.
  - Career-Page Reader: companies with `ats="custom"` that I watch (added as a "custom careers page"). robots.txt via the PoliteClient before rendering, per-host turn ≥ `CAREER_PAGE_MIN_INTERVAL_SECONDS`, Playwright headless Chromium, cleaned text + links (≤ 3 pages, ≤ 24k chars), sha256 hash: unchanged → no LLM; changed → LLM `CareerJobs` → Organizer `source=career_page`, vanished jobs deactivated, hash saved only on success. Chromium lives only in the `worker` Dockerfile target (one queue, small API image; Playwright ships arm64 builds).
- **M9 Learned weights + eval + Insights** (migration 0007):
  - Signals per rating, saved on `feedback.signals` when I rate (before the taste profile changes, so no leakage): AI, rerank, keyword/meaning/skills (new `matches` columns), taste, freshness, company boost, remote, stretch, plus the soft penalty.
  - `app/agents/learning.py`: numpy logistic regression (gradient descent, L2, class-balanced weights) on z-scored signals; time split (oldest 75% train, newest 25% validate). Final-score weights = coef ÷ std of the four blend parts, negatives clipped, normalised. Accepted only if the validation AUC of the final score with them beats the hand weights'; every training stored in `ranking_models` with the reason. Settings: "Use learned weights" (`settings.use_learned_weights`), current vs learned view, "Retrain now". Beat `learn_nightly` (05:30 UTC) retrains after `LEARN_RETRAIN_NEW_RATINGS` new ratings, re-scores when the active weights change, and re-runs the feedback eval.
  - Eval: `app/evaluation.py` + `scripts/eval_matching.py` (`run labels.jsonl`, `run --from-feedback`, `export-feedback`): precision@10 and nDCG@10 for retrieval → rerank → LLM → final, stored in `eval_runs`.
  - Insights page (`GET /api/insights`, `GET /api/learning`, `POST /api/learning/retrain`): good matches per run, precision per stage, hand vs learned weights with "what matters to you", LLM spend vs cap, registry by tier/ATS/discovered_via (a snapshot saved in each run's stats), run durations. Plain SVG/HTML charts, no chart library.
- **Phase 2:** Apply agent (LangGraph, batch approval). **Phase 3:** resume tailoring.

## Verification
- **pytest:**
  - collectors against recorded fixtures
  - deal-breaker rules on a labelled set of titles and descriptions
  - skill synonyms, dedupe, final-score math
  - taste profile on synthetic ratings
  - schedule loading
- **LLM outputs:** schema validated, plus a resume-parser test on 3 sample resumes
- **Matching eval script:** labelled (resume, job) pairs (hand-made or exported from 👍/👎), reporting precision@10 and nDCG@10 for each stage (retrieval only, + rerank, + LLM, final), stored in `eval_runs`
- **Local end-to-end:**
  1. `docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build`
  2. Upload a resume, finish the wizard
  3. Run now → Runs page shows each agent green and the funnel counts
  4. Feed shows labelled matches with reasons
  5. Submit a LinkedIn link + text → it appears scored
  6. 👍/👎 → ranking shifts
  7. The Interview tab renders
- **Phone:** after deployment, install the PWA from Safari and check login, feed, the Share Shortcut and the Interview tab
- **Scheduler:** a schedule 2 minutes ahead fires on its own; editing it applies without a restart
