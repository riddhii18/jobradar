# JobRadar

A personal, scheduled, multi-agent job finder driven by my master resume. It collects jobs from thousands of company job boards, free job APIs and LinkedIn links I share, ranks them against my resume with an explainable matching pipeline, and runs 24/7 on a free cloud VM. I use it from my iPhone as an installable web app.

- Plan and architecture: [docs/PLAN.md](docs/PLAN.md)
- Design Q&A (Interview tab): [docs/interview/](docs/interview/README.md)

## Status
M1–M9 are done: API, login, migrations, Celery worker and scheduler, CI, resume upload with an LLM Resume Reader agent, deal-breaker settings, collectors for six ATSes (Greenhouse, Lever, Ashby, Workday, SmartRecruiters, Workable) with self-growing board discovery and tiered polling, GitHub new-grad lists and optional job APIs, LinkedIn link submit, the matching pipeline with a ranked feed and feedback (using an O\*NET skill and title extract), the React PWA (served by Caddy), the prepared Oracle deployment, and (M8) LinkedIn alert emails, the Job Resolver and LinkedIn to-do tab, web push notifications and a Career-Page Reader for custom careers pages, and (M9) learned ranking weights from my 👍/👎, a per-stage matching eval and an Insights dashboard. See the Progress list in [CLAUDE.md](CLAUDE.md).

Contains information from the O\*NET 31.0 Database by the U.S. Department of Labor, Employment and Training Administration (USDOL/ETA), used under the [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) licence (modified extract in `backend/app/taxonomy/data/`). O\*NET is a trademark of USDOL/ETA.

## Use it on your laptop (current setup)
Daily use runs on my own laptop in laptop mode: only this computer can open it, at http://localhost. Step-by-step guide: [docs/run-locally.md](docs/run-locally.md). The Oracle server setup ([docs/deploy-oracle.md](docs/deploy-oracle.md)) stays ready for 24/7 runs and phone access later.

## Develop locally
Needs Docker Desktop. The dev files add live code reload and open the API on port 8000.

```powershell
Copy-Item .env.example .env   # then set POSTGRES_PASSWORD and GEMINI_API_KEY
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build
docker compose -f docker-compose.yml -f docker-compose.dev.yml exec api python -m app.cli create-user you@example.com
```

- The app: http://localhost (Caddy serves the PWA and forwards `/api`)
- API docs: http://localhost:8000/docs
- Health check: http://localhost:8000/api/health

After dependencies change (e.g. pulling a new milestone), add `--renew-anon-volumes` to the `up` command once: the dev setup keeps the image virtualenv in an anonymous volume, which otherwise stays on the old packages.

## Frontend (M5)
React + Vite + TypeScript + Tailwind, installable on iPhone (Safari → Share → Add to Home Screen). Screens: Feed, Job detail, LinkedIn (to-do list + add a link with its text), Runs (funnel + failing agents), Interview (renders `docs/interview/*.md`), and under More: Resume, Settings, Companies, Schedules.

For hot reload, run the backend with Docker as above, then:

```powershell
cd frontend
npm install
npm run dev      # http://localhost:5173, proxies /api to localhost:8000
npm run lint
npm test
npm run build
```

In Docker, the `web` service builds the app (multi-stage: Node → Caddy) and serves it. `SITE_ADDRESS` in `.env` is `:80` locally; set it to your domain on the server and Caddy serves HTTPS.

## Deploy
Production runs on an Oracle Cloud Always Free VM with Docker Compose, Caddy HTTPS and a DuckDNS domain. Step-by-step runbook: [docs/deploy-oracle.md](docs/deploy-oracle.md).

## Backend tests
```powershell
cd backend
uv sync
uv run pytest
uv run ruff check .
```

## Services
| Service | Role |
|---|---|
| `db` | Postgres 16 + pgvector |
| `redis` | Task queue broker |
| `api` | FastAPI; runs migrations on start |
| `worker` | Celery worker: runs agent tasks (its image adds headless Chromium for career pages) |
| `beat` | Celery Beat: queues a `tick` every minute that starts due schedules |
| `web` | Caddy: serves the built PWA and reverse-proxies `/api` to `api` |

## Resume (M2)
Log in at http://localhost:8000/docs, then `POST /api/resumes` with a PDF or DOCX. The worker parses it with the LLM in the background (the first run also downloads the ~130 MB embedding model). Check `GET /api/resumes/active`, correct fields with `PUT /api/resumes/{id}/overrides`, and set deal-breakers and the matching mode with `PATCH /api/settings`. Every LLM call is logged in the `llm_calls` table, and calls stop for the month once `LLM_MONTHLY_BUDGET_USD` is reached.

## Matching (M4)
After the collectors finish, each run embeds new jobs and runs the Matcher: deal-breakers → hybrid retrieval (top 200) → `bge-reranker-base` (top 50, including exploration picks) → LLM judge → final score. The first run downloads the reranker (~1 GB) and embeds every job, so it takes a while. `GET /api/runs` shows the funnel counts in `stats.funnel`, and each stage is an `agent_runs` row.

- `GET /api/feed` ranked jobs (`label`, `flag`, `status`, `show_hidden` filters)
- `POST /api/feedback` 👍/👎 with a reason; `PUT /api/jobs/{id}/status` saved / applied / hidden
- `GET /api/feed/suggested-roles` roles where I liked 3+ AI picks

## Learned weights, eval and Insights (M9)
- **Eval:** label jobs in a JSONL file (`{"job_id": 123, "relevant": true}` or `{"job_id": 123, "grade": 2}` per line), then in `backend/` run `uv run python -m scripts.eval_matching run labels.jsonl` for precision@10 and nDCG@10 after retrieval, rerank, the LLM judge and the final score. `run --from-feedback` uses your 👍/👎; `export-feedback labels.jsonl` writes them as a labels file. Results are saved in `eval_runs`.
- **Learned weights:** after 50 ratings (`LEARN_MIN_RATINGS`), a logistic regression on each rated job's signals learns the final-score weights. They're used only if they rank your newest ratings better than your hand-set weights (validation AUC) and Settings → "Use learned weights" is on. Retrains nightly after 10 new ratings, or with "Retrain now".
- **Insights** (More → Insights): good matches per run, precision per stage, hand vs learned weights with "what matters to you", LLM spend against the cap, registry size by tier/ATS/source, and run durations. API: `GET /api/insights`, `GET /api/learning`, `POST /api/learning/retrain`.

## LinkedIn alerts, resolver and to-do (M8)
- **Alerts:** forward LinkedIn job-alert emails from your main Gmail to a second Gmail, and give the app that inbox's IMAP app password (`IMAP_*` in `.env`). Each run reads the unseen alerts and saves the jobs (title, company, location, LinkedIn id). Setup: [docs/linkedin-alerts.md](docs/linkedin-alerts.md). Try it once with `python -m app.cli check-alerts`.
- **Job Resolver:** each run matches LinkedIn jobs to the company's own ATS posting (fuzzy title + location). Found ones show in the feed as the ATS posting, with its direct apply link.
- **LinkedIn to-do** (LinkedIn tab): jobs only on LinkedIn, best match first, with copyable Easy-Apply answers, "Open on LinkedIn" (you apply yourself), "Mark applied" and a box to paste the full description, which re-scores the job. The app never logs in to, fetches or automates LinkedIn.

## Notifications (M8)
Web push after each run ("3 new strong matches"), with quiet hours in Settings.

```powershell
docker compose exec api python -m app.cli generate-vapid   # paste the 3 lines into .env
docker compose up -d                                       # restart with the keys
```

Then Settings → Notifications → "Turn on for this device". On iPhone this needs iOS 16.4+ and the app added to the Home Screen first.

## Career pages (M8)
Companies → tick "Custom careers page" to add a company whose jobs are on its own site. The worker renders the page with headless Chromium (robots.txt checked first, at least 10 s between pages on one host), hashes the cleaned text, and only calls the LLM to list the jobs when the page changed.
