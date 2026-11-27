# M5 verification: combined M1–M5 Docker check

Date: 2026-11-26/27. Windows 11, Docker Desktop (8 CPUs), `docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build --renew-anon-volumes`. The database volume already held the M3 data (150 companies, 25,705 jobs, migrations up to 0003).

## Results

| Step | Result |
|---|---|
| Containers | `db`, `redis`, `api`, `worker`, `beat`, `web` (Caddy) all up |
| Migrations | **0004 failed on real Postgres** (bug 1 below). After the fix: `0003 → 0004` applies, and `downgrade 0003` + `upgrade head` round-trips |
| Caddy | `http://localhost/` serves the PWA (`no-cache` on `index.html`, `sw.js`, manifest; `application/manifest+json`); `/api/*` proxies to FastAPI; deep links like `/jobs/123` fall back to `index.html` |
| Smoke user + `seed-companies` | Created; seed reported 150 already present |
| Resume upload | Fictional one-page PDF (`backend/tests/fixtures/sample_resume.pdf`). Real Resume Reader (Gemini) parsed it in ~63 s: level `new_grad`, 0.75 years, targets Backend / Software / Junior Backend / Cloud Engineer, related Full Stack / DevOps / Systems Engineer, sponsorship false. bge-small embedding stored |
| Run #5 (first run) | 150/150 collectors OK. Job Embedder embedded 24,626 jobs in **52 min** (~470/min average on CPU). Filters 24,626 → 9,522 (15,104 hidden). Retrieval on real Postgres (FTS `ts_rank` + pgvector `<=>`) 9,522 → 200 in **0.55 s**. Reranker downloaded `bge-reranker-base` and ranked 200 → 50 (20 exploration picks, Explore mode) in 150 s. Judge: 20 OK, **30 failed with HTTP 429** (bug 3). Score stage **crashed** (bug 2), run failed |
| Run #6 (after fixes) | Succeeded in **5 min 20 s**. Funnel: fetched 24,627 → passed filters 9,522 → retrieved 200 → reranked 50 → judged 50 (20 from cache, 30 LLM calls, no 429s, 0 skipped for budget) → strong 0, possible 6 |
| Rerank scores | 1.1–79.9 on the 0–100 scale (mean 9.7 over all 200): sane, sigmoid squashing works |
| Browser (built-in, through Caddy) | Login ✓, Feed ✓ (score chip, badges, reasons, ✓/✗ skills, soft deal-breaker reason), 👍 ✓ and 👎 with reason "Too senior" ✓ (taste re-score moved them 68→69 and 63→62), Job detail deep link ✓, Settings → Explore → Save ✓ ("re-checked" message, re-filter task ran), Interview ✓ (11 topics, search, GFM tables), Runs on a 375×812 viewport ✓ (funnel bars, failed run's error), Resume / Companies / Schedules (cron preview) ✓ |
| Cleanup | Smoke user deleted (cascades sessions, resume, matches, judge cache, settings), its 2 feedback rows, its 113 `llm_calls` rows and the uploaded PDF removed. Companies (150) and jobs (25,712, now with embeddings) kept |

Top feed results (run #6, final score / AI score):
1. 68 / 95: Backend Software Engineer – University Graduate 2027, Verkada (San Mateo; lowered by the soft location rule)
2. 63 / 65: Software Engineer – Backend, Abnormal Security (Remote UK; Stretch, asks 3–5 years)
3. 59 / 75: Backend Software Engineer – Application Development, Palantir (New York)
4. 58 / 75: Backend Software Engineer – Infrastructure, Foundations, Palantir (New York)

## Bugs found and fixed
1. **Migration 0004** reused one `sa.ForeignKey` object for several columns (`This ForeignKey already has a parent`). Tests use `create_all`, so only real Alembic caught it. Now each column gets a new ForeignKey.
2. **Score stage crash**: jobs that pass the filters but miss the top 200 have `label=None`, and the label counter was passed as `**kwargs` with a `None` key. Now counted as `unranked`. Regression test: `test_jobs_outside_the_top_k_stay_unranked`.
3. **Judge hit Gemini's free-tier rate limit** (50 calls in a burst → 30 × 429). The adapter now waits `LLM_MIN_INTERVAL_SECONDS` (default 4 s = 15/min) between calls per process; Ollama calls aren't paced. Test: `test_calls_are_paced_for_the_free_tier`.
4. **Default model retired**: `gemini/gemini-2.5-flash` returns 404 "no longer available to new users". Default is now `gemini/gemini-3.1-flash-lite` (config, compose, `.env.example`).
5. **Resume retry** kept showing `failed` until the worker picked it up; it now resets to `queued` and clears the error.
6. Settings help text claimed fixed stretch years per mode; it now mirrors `stretch_years()` (Focused 0, Balanced = setting, Explore = setting + 1).

## Not covered / notes
- Ollama fallback isn't installed locally (`qwen2.5:7b` not found), so fallback calls failed as expected; that's M6.
- First-run embedding is slow on CPU (52 min for ~25k jobs). Later runs only embed new or changed jobs (2 in run #6).
- AI scores are much higher than final scores (95 → 68): the soft location penalty and middling retrieval/freshness pull them down. Worth tuning with the eval script once there are labels.
- HTTPS, the phone install and the Apple Shortcut are checked after deployment (M6).
