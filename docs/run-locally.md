# Run JobRadar on your laptop (laptop mode)

JobRadar runs entirely on your own Windows laptop with Docker Desktop. You use it in the laptop's browser at **http://localhost**. Nothing is reachable from other devices or the internet.

The cloud setup (`docs/deploy-oracle.md`) stays available if you want 24/7 runs or phone access later. Nothing in the app changes between the two; only a few `.env` values differ.

## What to expect
- **Runs happen only while the laptop is on and Docker Desktop is running.** If the laptop was asleep at a scheduled time, the scheduler notices when it wakes and runs **once** to catch up; it doesn't repeat every missed time.
- **First run is slow:** fingerprinting (embedding) every job takes roughly 50 minutes on a laptop CPU, done once. Later runs only process new or changed jobs (a few minutes).
- **Memory:** the whole stack uses roughly 4–6 GB of RAM while a run is active.

## One-time setup
1. **Docker Desktop**
   - Settings → General → tick **"Start Docker Desktop when you sign in to your computer"**.
   - Settings → Resources: give it at least **6 GB** of memory if your laptop has 16 GB.
2. **`.env`** in the project folder (copy from `.env.example` if it doesn't exist). Laptop-mode values:
   ```
   SITE_ADDRESS=:80
   BIND_ADDRESS=127.0.0.1
   COOKIE_SECURE=false
   LOGIN_REQUIRED=false
   COMPOSE_PROFILES=
   ```
   `LOGIN_REQUIRED=false` removes the login screen: you're the only user, and only this laptop can open the app. To make up for having no login, the app only answers requests addressed to `localhost` and refuses changes sent from other websites open in your browser (`backend/app/local_guard.py`). Never use `LOGIN_REQUIRED=false` without `BIND_ADDRESS=127.0.0.1`.
   Also set `POSTGRES_PASSWORD` (any long random string) and `GEMINI_API_KEY` (free key from https://aistudio.google.com/apikey). The other keys (Adzuna, Jooble, USAJobs, IMAP, VAPID) are optional.
3. **Start the app** (from the project folder, in PowerShell):
   ```powershell
   docker compose up -d --build
   ```
   The containers have `restart: unless-stopped`, so from now on they start by themselves whenever Docker Desktop starts.
4. **Add the starter companies** (once):
   ```powershell
   docker compose exec api python -m app.cli seed-companies
   ```
5. Open **http://localhost** (no login), upload your resume on the **Resume** page, set your deal-breakers in **Settings**, and add a schedule (e.g. weekdays at 9:00) on **Schedules**. Press **Run now** for the first run.

## Day to day
- Just open **http://localhost**. If the page doesn't load, check that Docker Desktop is running.
- **Update after pulling new code:**
  ```powershell
  git pull
  docker compose up -d --build
  ```
- **Stop everything** (data is kept): `docker compose stop`
- **Logs** (e.g. when a run fails): `docker compose logs worker --tail 100`

## Backups
The `backup` container writes a nightly database dump (`pg_dump`, gzip) into the project's `backups\` folder and keeps 14 days. Dumps only happen while the laptop is on. To keep a copy safe, copy that folder to OneDrive or an external drive now and then.

Restore (this replaces the current database). The `backup` container has the database login and the `backups` folder, so the restore runs inside it, which also avoids needing `gunzip` on Windows:
```powershell
docker compose stop api worker beat
docker compose exec backup sh -c 'gunzip -c /backups/<file>.sql.gz | psql -v ON_ERROR_STOP=1'
docker compose start api worker beat
```
Replace `<file>` with a name from the `backups` folder, e.g. `jobradar-2026-12-01_0300`.

## Optional: local fallback AI (Ollama)
Off by default because it needs about 2–3 GB of extra RAM and is slow on a laptop CPU (1–2 minutes per answer). To turn it on, set `COMPOSE_PROFILES=llm` in `.env` and run `docker compose up -d`. The first start downloads the `qwen2.5:3b` model (about 1.9 GB).

## Not available in laptop mode
- Phone access, installing the app on an iPhone, and push notifications (they need HTTPS from a reachable address).
- The Apple Shortcut for sharing LinkedIn links. Use **Add LinkedIn job** in the browser instead.

Both come back if you later use Tailscale (private HTTPS to your own devices) or the Oracle server.
