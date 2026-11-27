# 10 · Hosting and deployment

### Q: Where does it actually run today?
On my own laptop, in Docker Desktop: the same production compose file, with three `.env` settings changed (`BIND_ADDRESS=127.0.0.1` so only my laptop can open it, `SITE_ADDRESS=:80` for plain http://localhost, and `COOKIE_SECURE=false` because there's no HTTPS on localhost). It's a deliberate trade-off: $0, no public attack surface, and my resume never leaves my machine except for LLM calls. The cost is availability: schedules only run while the laptop is on. If it was asleep at a scheduled time, the scheduler runs once when it wakes (the `tick` compares the cron's next time after `last_run_at` with now), so I never get a pile of duplicate runs. The cloud setup below is fully prepared, so moving to 24/7 is a config change, not a rewrite.

### Q: There's no login on your laptop. Isn't that insecure?
Turning the login off (`LOGIN_REQUIRED=false`) is only allowed together with listening on `127.0.0.1`, so no other device can connect. The remaining risk is the browser itself: any website I visit can make my browser send requests to `http://localhost`. Two checks in `app/local_guard.py` replace the login:
- **DNS rebinding:** a malicious site can point its own domain at 127.0.0.1 so the browser treats my API as "same origin" and lets it read responses. The browser still sends that site's domain in the `Host` header, so the API only answers `localhost` / `127.0.0.1`.
- **Cross-site writes (CSRF):** another site can't read my API, but it could still make the browser send a POST. For POST/PUT/PATCH/DELETE the API rejects requests whose `Origin` is another site or whose `Sec-Fetch-Site` is `cross-site`.

Reads from other sites are already blocked by the browser's same-origin policy (I send no CORS headers). On a server, the login comes back with one setting.

### Q: Why did you build a deployment you don't use?
To keep the option open and to separate "the app" from "where it runs". The containers, healthchecks, backups and security headers are identical in both places; only the host and three settings change. That's the point of twelve-factor-style config: the environment decides, not the code.

### Q: Where would it run in the cloud?
On an **Oracle Cloud Always Free** ARM VM (up to 4 CPUs and 24 GB RAM). Everything runs in **Docker Compose**: Postgres, Redis, the API, Celery workers, Celery Beat, Caddy and a backup container, plus Ollama as an optional compose profile. It runs 24/7 at $0 and doesn't depend on my laptop. The VM is ARM (Ampere), so every image I use is multi-arch and PyTorch comes from the CPU-only wheel index, which has `aarch64` builds.

### Q: Why not AWS, GCP, Render or Railway?
AWS/GCP free tiers are tiny or expire after 12 months. Render and Railway free tiers sleep or are no longer free. Oracle's free tier is the only one with enough RAM for workers, a local LLM, embeddings and Playwright.

### Q: How is it secured?
- Only Caddy publishes ports (80/443). Postgres, Redis and the API are reachable only on the internal Docker network. On Oracle there are two firewalls to open: the VCN security list and the VM's own iptables.
- HTTPS via **Caddy** with automatic Let's Encrypt certificates on a free **DuckDNS** domain, plus security headers: HSTS, a strict Content-Security-Policy (only our own scripts, no third parties), `nosniff`, `Referrer-Policy`, no framing
- Single-user login with argon2-hashed passwords and HTTP-only, HTTPS-only session cookies
- **Login rate limit:** 5 failed logins per IP per 15 minutes, then HTTP 429 with `Retry-After`. It's an in-memory sliding window, which is enough because the API is one process; with several processes I'd move it to Redis. Uvicorn trusts `X-Forwarded-For` from Caddy so it sees the phone's IP, not the proxy's.
- API docs (`/docs`, `/openapi.json`) are off in production unless `ENABLE_API_DOCS=true`
- Secrets only in a server-side `.env` (`chmod 600`), never in the public repo; `.env.example` lists every setting

### Q: How do you deploy and operate it?
- `deploy/bootstrap.sh` sets up a fresh Ubuntu VM once (firewall, Docker, deploy user, clone). `deploy/update.sh` is the whole deploy: `git pull`, `docker compose build`, `up -d`, prune. Migrations run when the API container starts.
- Healthchecks: the API's `/api/health` (which also queries the database) and `celery inspect ping` for the worker; Caddy waits for a healthy API. `restart: unless-stopped` everywhere, and log rotation (10 MB × 3 files per container) so logs can't fill the disk.
- CI validates the compose files and builds the images (amd64) on every push.

### Q: What about backups?
A `backup` container runs `pg_dump | gzip` every night into a host folder and deletes dumps older than 14 days. It uses the same Postgres image as the database so `pg_dump` matches the server version, writes to a temp file first so a failed dump never looks complete, and uses `--clean` so a restore is one `psql` command. Backups on the same disk don't survive losing the VM, so I copy them to my laptop with `scp`.

### Q: Why a 3B local model and not 7B?
It's only the fallback when Gemini fails. On 4 ARM cores without a GPU a 7B model generates a few tokens per second, so one judge answer takes 1–2 minutes; the 3B model is about twice as fast, needs ~2 GB of RAM instead of ~5 GB, and still produces valid JSON for the schema (which is validated anyway). It's a setting, so I can switch to 7B.

### Q: How does it reach my iPhone?
As a **PWA**: I open the site in Safari → Add to Home Screen. It runs full-screen and supports web push notifications (iOS 16.4+). No App Store, no Mac, no developer fee.

### Q: How would you scale it to many users?
- Add multi-tenancy (user_id on every table) and run workers on more VMs, scaling each queue independently
- Move the broker to a managed Redis or RabbitMQ, vector search to Qdrant at millions of vectors, and the LLM to a paid tier with batching
- Kubernetes only once there are several machines to manage
