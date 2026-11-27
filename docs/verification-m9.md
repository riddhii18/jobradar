# M9 verification: combined M6–M9 Docker check

Date: 2026-11-27 (UTC). Windows 11, Docker Desktop (8 CPUs, x86_64), `docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build --renew-anon-volumes`. The database volume held the M5 data (150 companies, 25,712 jobs, migrations up to 0004). M6–M8 had only been tested with pytest before this; this is their first real run.

## Results

| Step | Result |
|---|---|
| Build | **Worker image failed to build** (bug 1). After the fix all images build |
| Containers | `db`, `redis`, `api`, `worker` healthy (healthchecks); `beat`, `web` (Caddy), `backup` up (no healthcheck defined) |
| Migrations | `0004 → 0005 → 0006 → 0007` applied on the existing database; 150 companies and 25,712 jobs kept |
| Caddy headers | CSP (`script-src 'self'`, `connect-src 'self'`, `frame-ancestors 'none'`…), HSTS, `nosniff`, `X-Frame-Options: DENY`, Referrer- and Permissions-Policy all present. The PWA (login, feed, Insights SVG charts, Settings, LinkedIn, Companies) works under them; no inline-script breakage |
| Smoke user + resume | Temporary user; `sample_resume.pdf` parsed by Gemini in **~38 s** with embedding |
| Run #7 (Run now, all) | **16 min 22 s.** Tiered polling: all 150 seed boards *not due* (polled < 20 h ago in M5), so none fetched. GitHub new-grad list: 1,519 rows, 1,460 new jobs, **399 boards queued** for discovery. Adzuna/Jooble/USAJobs skipped (no keys in `.env`). Resolver checked the 3 alert jobs (0 matched → `linkedin_only`). Embedder 1,288 jobs in 87 s. Funnel: 25,915 active → 10,034 passed filters (162 s) → 203 retrieved (200 + 3 LinkedIn-only, 4.5 s) → 50 reranked (279 s) → 48 judged (48 LLM calls, 429 s; 2 Gemini 60 s timeouts, Ollama not up yet) → **0 strong, 6 possible** |
| Discovery verification | `verify-discoveries --limit 100`: **4 min 28 s**, 70 verified (27 Ashby, 24 Greenhouse, 13 Workday, 6 Workable), 2 rejected (404), 4 SmartRecruiters blocked (by design), 24 Workday "blocked" (bug 2: really a 429 on robots.txt) |
| Run #8 (new ATS collectors) | **21 min 27 s.** Tiered polling: 147 not due, **73 polled** (70 new tier-3 boards + 3 tier 1). Ashby 27/27, Greenhouse 26/26, Lever 1/1, Workable 6/6 OK; Workday 0/13 (9 "robots disallowed" = bug 2, 4 HTTP 429 = bug 3). 4,828 jobs fetched, 4,005 new. Embedder 3,947 jobs in 14.5 min (CPU shared with the Ollama pull and pytest). Funnel: 29,839 → 11,511 → 203 → 50 → 50 judged (31 from cache, 19 LLM calls, 0 failed) → **3 strong, 6 possible**. Tiers after the run: 4 / 189 / 27. Notifier counted 3 strong, sent 0 (no subscription left) |
| Ollama (`--profile llm`) | Practical locally: image + `qwen2.5:3b` (1.9 GB) pulled in ~20 min. **Fallback confirmed**: with the primary set to a nonexistent Gemini model, the adapter logged the 404 and `ollama/qwen2.5:3b` answered a structured call correctly in **113 s** (cold load, CPU busy). Stopped afterwards; the model stays in the `ollama` volume |
| Career-Page Reader | Chromium launches in the worker image (`chromium_headless_shell-1255`). robots.txt of python.org allows `/jobs/`; rendered in **4.7 s**, 6,097 chars, 139 links after cleaning. Images/fonts blocked, so the page shows its "scripts did not run" fallback note; the job text is still there |
| ARM64 | **Still unverified**: this machine is x86_64. The worker build now installs `libatomic1` explicitly, which arm64 also needs, but `playwright install --with-deps` on aarch64 hasn't been run |
| Web push | `.env` had no VAPID keys, so throwaway test keys were generated in-container and appended to `.env` without printing them (see Notes). `/api/push/config` → configured; subscribe with an FCM-shaped endpoint → 204; unknown push host → 422. Send path with `pywebpush.webpush` mocked: success → "sent" (+ `last_success_at`), 410 → "removed" (subscription deleted). No real push (needs HTTPS + phone, after deploy) |
| LinkedIn alerts | `linkedin_alert_1.eml` fed through `read_alerts` with an in-memory mailbox: 1 email, 3 cards, 3 new jobs, marked seen. The to-do tab listed all three (scores 58 / 52 / 28, "provisional"); "Prepare answers" generated the fit blurb, facts and skill years (Gemini, 50 s) |
| M9 in Docker | Feedback rows carry `signals` (taste before the rating; company boost from an earlier like of the same company). "Retrain now" with 6 ratings → `not_enough` and a feedback eval in `eval_runs` (precision@10 0.50 at every stage, nDCG@10 0.68 retrieval → 0.95 final; 6 labels, so meaningless beyond "it runs"). One forced training with `LEARN_MIN_RATINGS=5` stored a `ranking_models` row on Postgres and the AUC guard rejected it. `scripts.eval_matching run --from-feedback`, `export-feedback`, `run labels.jsonl` and `learn_nightly()` (skipped: below threshold) all work; Beat lists `learn-nightly` |
| Browser (built-in, through Caddy) | Login ✓, Insights ✓ (matches-per-run bars, precision per stage, weights table, spend $0.05 / $5 cap, registry by tier/ATS/source, run durations), Settings ✓ (Notifications "Turn on for this device", learned-weights toggle + current vs learned table), LinkedIn to-do ✓, Companies ✓ (tiers, "found via", failing Workday board) |
| Cleanup | Smoke user deleted (cascades its resume, matches, settings, helpers, ranking model), its 6 feedback rows, 1 eval run, the session's 75 `llm_calls` rows, the uploaded PDF and the 3 fictional fixture alert jobs. Kept: 220 companies (150 seed + 70 verified), 31,177 jobs, runs #7–#8, the discovery queue |

## Bugs found and fixed
1. **Worker image didn't build**: `playwright install --with-deps` runs Playwright's bundled Node, which needs `libatomic1`; `python:3.12-slim` lacks it (exit 127). The Dockerfile now installs it first (and the collapsed one-line `RUN` is split again).
2. **A robots.txt fetch failure was cached for 24 h**: Workday answered 429 for robots.txt, the client treated that as "disallow" (right, per RFC 9309) but kept it for the full robots cache, so the host stayed blocked for that worker process all day, and discovery marked such boards `blocked` for good. Now a failed fetch is retried after 10 min (`ROBOTS_RETRY_SECONDS`), raises `RobotsUnavailable` (a `RobotsDisallowed` subclass), and discovery keeps those candidates `pending`. The 24 Workday candidates wrongly marked `blocked` were reset to `pending`. Tests: `test_unavailable_robots_is_retried_after_a_short_while`, `test_unavailable_robots_txt_is_retried_not_blocked`.
3. **Workday throttling across tenants**: every tenant (`x.wdN.myworkdayjobs.com`) had its own rate-limit turn, but they share one front door, which then returned 429 to everything from this IP for a while. All `*.myworkdayjobs.com` hosts now share one rate-limit turn per worker process (`SHARED_RATE_LIMIT_SUFFIXES`; robots.txt stays per tenant). Test: `test_workday_tenants_share_one_rate_limit`. Not re-checked live: Workday was still throttling this IP after the runs.
4. **Test expectation**: the orchestrator test compared run stats exactly and broke on the new `registry` snapshot; it now checks the snapshot too.

## Checks
- Backend: `ruff check` clean, **352 pytest tests pass** (12 new in `test_learning.py`, 3 new robots/rate-limit tests).
- Frontend: `tsc -b`, `eslint`, **18 vitest tests** (3 new for the Insights helpers), `vite build` OK. The main chunk is > 500 kB (as before M9; react-markdown and the interview docs); the Insights page adds no chart library.

## Not covered / notes
- **`.env` now has `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY` and `VAPID_SUBJECT=mailto:you@example.com`** (throwaway local test keys, never printed). Generate fresh ones on the server (`python -m app.cli generate-vapid`) and set your real contact as the subject.
- No Adzuna/Jooble/USAJobs/IMAP keys in `.env`, so those feeds and the real mailbox were skipped (as designed); they're covered by fixture tests.
- The 13 Workday boards failed once (consecutive_failures = 1) and retry on their next due poll; 5 failures in a row would disable them.
- Learned weights need 50 real ratings before the first training; there are no real numbers yet (`docs/interview/05` and `13` say so).
- Gemini Flash-Lite is sometimes slow (two 60 s timeouts in run #7, a 50 s Easy-Apply call); the Ollama fallback covers it but takes ~1–2 min per call on CPU.
- HTTPS, a real phone push, the iPhone install and arm64 builds are checked after deployment on the Oracle VM.
