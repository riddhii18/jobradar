# 01 · Architecture overview

### Q: Explain your project in 30 seconds.
JobRadar is a personal job-discovery system. I upload my master resume and it turns that into a structured profile. Then, on a schedule I set, a set of independent agents collects jobs from thousands of company job boards, free job APIs and LinkedIn links I share. A multi-stage ranking pipeline scores every job against my resume and explains why. It runs 24/7 on a free cloud VM, and I use it from my iPhone as an installable web app.

### Q: What are the main components?
- **React PWA** on the phone: feed, job details, settings, interview tab.
- **FastAPI** backend: auth, resume upload, feed, settings, LinkedIn link submit, feedback.
- **PostgreSQL + pgvector**: all data, plus vector and full-text search.
- **Redis + Celery**: task queue. Each agent is a Celery worker task.
- **Celery Beat**: a clock that ticks every minute and starts runs from schedules stored in the database.
- **LiteLLM**: one adapter for any LLM provider, with a local Qwen fallback.
- **Caddy**: HTTPS reverse proxy. Everything runs in Docker Compose.

### Q: Walk me through one scheduled run.
1. Beat ticks; a schedule is due, so an `orchestrate` task is queued.
2. The orchestrator marks the `run` as running, writes one `agent_runs` row per job board, and queues one collector task per board.
3. Collector agents fetch jobs in parallel, with robots.txt checks, per-host rate limits and automatic retries. A failing board is recorded on its own `agent_runs` row and never fails the run.
4. The organizer normalises each board's postings into one schema, upserts them and de-duplicates. The last collector to finish adds up all `agent_runs` into the run's stats.
5. The matcher runs the funnel: rules → hybrid retrieval → reranker → LLM judge → final score.
6. The notifier sends a push notification for new strong matches.

### Q: Why split it into agents?
Single responsibility and failure isolation. Agents only communicate through the queue and the database, so if the Workday collector breaks, everything else still runs. Each agent has its own retry policy and concurrency limit, and its own logs in an `agent_runs` table, which makes debugging easy.

### Q: How do user-edited schedules work without restarting anything?
Schedules live in Postgres as cron expressions. Instead of hard-coding them into Celery Beat, Beat runs one `tick` task every minute that checks which schedules are due, using `croniter`. Editing a schedule in the app takes effect on the next tick. No restart needed.

### Q: How does the run know when all its collector tasks are done?
Every collector commits its own result first, then counts the run's unfinished `agent_runs`. Whoever sees zero tries `UPDATE runs SET status='finalizing' WHERE id=… AND status='running'`. That update is atomic, so exactly one task wins and writes the stats, even if two finish at the same moment. A Celery chord would do the same, but it needs a result backend; the database I already have is enough.
