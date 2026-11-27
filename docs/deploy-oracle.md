# Deploying JobRadar on Oracle Cloud (Always Free)

A step-by-step runbook, from no account to the app on your iPhone over HTTPS. Allow about an
hour the first time. Everything here is free: Oracle's Always Free tier, a DuckDNS domain,
Let's Encrypt certificates (via Caddy) and the free Gemini API tier.

What you end up with:

```
iPhone (PWA) ──HTTPS──► jobradar.duckdns.org ──► Oracle VM (Ubuntu, arm64, Docker Compose)
                                                   web (Caddy: HTTPS, app, /api proxy)  ← only open ports
                                                   api · worker · beat · db · redis · backup
                                                   ollama (optional, profile "llm")
                                                   duckdns (optional, profile "duckdns")
```

---

## 1. Sign up for Oracle Cloud Free Tier

1. Go to <https://www.oracle.com/cloud/free/> → **Start for free**.
2. **Home region:** pick it carefully, it can't be changed later and Always Free resources
   only exist there. Pick one near you; big regions (e.g. Frankfurt, Ashburn, Phoenix) often
   have *less* free Ampere capacity than smaller ones.
3. **Card verification:** Oracle asks for a credit/debit card to prove you're a person. It
   places a small temporary hold and **doesn't charge** you as long as the account stays on
   the Free Tier. Prepaid and virtual cards are often rejected; use a normal card with the
   same name and address as the account.
4. Don't upgrade to "Pay As You Go" unless you want to: it's not needed. (Some people upgrade
   because PAYG accounts get Ampere capacity more easily; Always Free resources stay free
   either way, but then mistakes *can* cost money. Set a budget alert if you do.)

## 2. Create an SSH key (on your laptop)

If you don't already have `~/.ssh/id_ed25519.pub`:

```powershell
ssh-keygen -t ed25519 -C "jobradar-vm"
```

Press Enter for the default path and choose a passphrase. You'll paste the **.pub** file's
contents into Oracle. The private key (without `.pub`) never leaves your laptop.

## 3. Create the Ampere A1 VM

Console → **Compute → Instances → Create instance**:

| Setting | Value |
|---|---|
| Name | `jobradar` |
| Image | **Canonical Ubuntu 24.04** (22.04 also works); pick the non-"Minimal" image, and make sure it's the **aarch64** build |
| Shape | **Change shape → Ampere → VM.Standard.A1.Flex**, **4 OCPU, 24 GB** memory (the whole Always Free allowance) |
| Networking | Create a new VCN + public subnet (default), **Assign a public IPv4 address: yes** |
| SSH keys | **Paste public key** → the contents of `id_ed25519.pub` |
| Boot volume | Default (~47 GB) is enough; up to 200 GB total is free |

Click **Create**. After a minute it shows **Running** with a **Public IP address**: note it.

### "Out of capacity" errors

Free Ampere capacity is popular. If creating fails with *Out of host capacity*:

- **Retry** later: capacity frees up all the time; early morning in your region's time zone
  works best. Retrying every few minutes for an hour or two usually succeeds.
- Try another **availability domain** (the AD-1/AD-2/AD-3 choice under *Placement*), if your
  region has more than one.
- **Start smaller** (1 OCPU / 6 GB), then once it exists: Instance → **Edit → Shape** → raise
  to 4 OCPU / 24 GB (needs a reboot; may also say "out of capacity", just retry later). The
  app runs on 1 OCPU / 6 GB without the `llm` profile, only slower.
- A different region only helps if you're creating a new account (home region is fixed).

> Oracle may reclaim *idle* Always Free instances (CPU, network and memory use all very low
> over 7 days; check Oracle's current "idle compute instances" rule). Scheduled runs help, but
> a mostly idle personal app can still qualify. Pay As You Go accounts aren't subject to it,
> and you'd get an email warning first. Backups copied off the server (below) are your safety net.

## 4. Open ports 80 and 443 in the VCN

Two firewalls block web traffic: Oracle's network (here) and the VM's own iptables (the
bootstrap script handles that one).

Instance page → **Primary VNIC → Subnet** link → **Security Lists → Default Security List
→ Add Ingress Rules**, add two rules:

| Source CIDR | IP protocol | Destination port |
|---|---|---|
| `0.0.0.0/0` | TCP | `80` |
| `0.0.0.0/0` | TCP | `443` |

(Optional, for HTTP/3: a third rule, UDP 443.) Port 22 (SSH) is already open. Port 80 must
be open even though the app is HTTPS-only: Let's Encrypt checks it to issue the certificate,
and Caddy uses it to redirect `http://` to `https://`.

## 5. Get a DuckDNS domain

1. Go to <https://www.duckdns.org>, sign in (GitHub, Google, ...).
2. Add a subdomain, e.g. `jobradar` → you get `jobradar.duckdns.org`.
3. Set **current ip** to the VM's public IP and click **update ip**.
4. Copy the **token** shown at the top (keep it secret; it goes only into `.env`).

Check from your laptop (may take a minute):

```powershell
nslookup jobradar.duckdns.org
```

## 6. Bootstrap the VM

From your laptop:

```powershell
ssh ubuntu@<public-ip>
```

On the VM (replace the repo URL with yours):

```sh
curl -fsSLO https://raw.githubusercontent.com/<you>/jobradar/main/deploy/bootstrap.sh
less bootstrap.sh            # read what it does before running it with sudo
sudo bash bootstrap.sh https://github.com/<you>/jobradar.git
```

[`deploy/bootstrap.sh`](../deploy/bootstrap.sh) is safe to run again. It:

1. **Opens ports 80/443 in iptables.** Oracle's Ubuntu images ship rules in
   `/etc/iptables/rules.v4` that end in a `REJECT` for everything but SSH, so even with the VCN
   rule from step 4 web traffic would be refused. The script inserts `ACCEPT` rules for
   80/443 and saves them with `netfilter-persistent` so they survive reboots. (Don't use
   `ufw` on these images: it fights with Oracle's rules.)
2. **Installs Docker Engine + the compose plugin** from Docker's official apt repository.
3. **Creates the `jobradar` deploy user**, in the `docker` group, with the same SSH keys as
   `ubuntu`. From now on, log in as this user.
4. **Clones the repo to `/opt/jobradar`** and creates `/opt/jobradar/.env` from
   `.env.example`, with a random `POSTGRES_PASSWORD` and `chmod 600`.

## 7. Fill in `.env`

```sh
exit                                  # leave the ubuntu session
ssh jobradar@<public-ip>
cd /opt/jobradar
nano .env
```

`.env` is the only place secrets live. It's git-ignored and never leaves the server.
(If you'd rather prepare it on your laptop: `scp .env jobradar@<ip>:/opt/jobradar/.env`, then
`chmod 600 .env` on the server.)

| Variable | What to set on the server |
|---|---|
| `SITE_ADDRESS` | Your domain, e.g. `jobradar.duckdns.org`. Caddy then gets a Let's Encrypt certificate and serves HTTPS. (`:80` = plain HTTP, local only.) |
| `COMPOSE_PROFILES` | Optional services: `llm,duckdns` for both, `duckdns` for just the IP updater, empty for neither. |
| `POSTGRES_USER` / `POSTGRES_DB` | Leave as `jobradar`. |
| `POSTGRES_PASSWORD` | Already a random value from bootstrap. Don't change it after the first start (the database keeps the old one). |
| `COOKIE_SECURE` | `true` (the login cookie is only sent over HTTPS). |
| `SESSION_DAYS` | How long a login lasts (default 30). |
| `LOGIN_MAX_FAILURES` / `LOGIN_WINDOW_SECONDS` | Login rate limit: 5 failures per IP per 900 s, then HTTP 429. |
| `ENABLE_API_DOCS` | `false`. Set `true` only to browse `/docs` temporarily. |
| `LLM_MODEL` | `gemini/gemini-3.1-flash-lite` (free tier). |
| `GEMINI_API_KEY` | Free key from <https://aistudio.google.com/apikey>. |
| `LLM_FALLBACK_MODEL` | `ollama/qwen2.5:3b` with the `llm` profile; empty for no fallback. |
| `OLLAMA_MODEL` | Model the `llm` profile downloads; must match the fallback name after `ollama/`. |
| `OLLAMA_API_BASE` | `http://ollama:11434` (the `llm` profile's container). |
| `LLM_MONTHLY_BUDGET_USD` | Hard monthly cap on logged LLM spend (default 5). |
| `LLM_MIN_INTERVAL_SECONDS` | 4 = 15 requests/min, the free Gemini limit. |
| `LLM_TIMEOUT_SECONDS` / `OLLAMA_TIMEOUT_SECONDS` | Per-answer timeouts: 60 s hosted, 180 s for the local CPU model. |
| `CRAWLER_CONTACT` | Your repo URL, sent in the collectors' User-Agent so site owners can reach you. |
| `MAX_UPLOAD_MB` | Largest resume upload (default 5). |
| `DUCKDNS_DOMAIN` | Just the subdomain: `jobradar` (not `jobradar.duckdns.org`). |
| `DUCKDNS_TOKEN` | The token from duckdns.org. |
| `BACKUP_HOUR_UTC` / `BACKUP_KEEP_DAYS` | Nightly `pg_dump` time (UTC) and retention (3, 14). |
| `IMAP_*`, `LINKEDIN_ALERT_SENDERS` | Optional: the second Gmail for LinkedIn alerts. See [linkedin-alerts.md](linkedin-alerts.md). |
| `VAPID_PUBLIC_KEY` / `VAPID_PRIVATE_KEY` / `VAPID_SUBJECT` | Optional web push. After the first start: `docker compose exec api python -m app.cli generate-vapid`, paste the lines here, `docker compose up -d`. Subject: `mailto:` + your email. |

## 8. Start it

```sh
cd /opt/jobradar
docker compose up -d --build
docker compose ps
```

The first build takes ~10 minutes on the VM (Python packages incl. the CPU-only torch wheel,
then the React build). Wait until `api` and `worker` show **(healthy)**. With the `llm`
profile, `ollama-pull` downloads the model (~2 GB) once and then shows **Exited (0)**: that's
expected.

Then create your login and data (each runs inside the api container):

```sh
docker compose exec api python -m app.cli create-user you@example.com     # asks for a password
docker compose exec api python -m app.cli seed-companies                  # 150 company job boards
docker compose exec api python -m app.cli discover-commoncrawl --limit 200  # optional: queue more boards
docker compose exec api python -m app.cli create-api-token you@example.com  # for the Apple Shortcut
```

Discovered boards are checked by an hourly task (or `python -m app.cli verify-discoveries`).
Free job-API keys (Adzuna, Jooble, USAJobs) are optional; see `.env.example` for signup links.

`create-api-token` prints the token **once**: put it straight into the Shortcut (see
[apple-shortcut.md](apple-shortcut.md), with `https://<your-domain>/api/linkedin` as the URL).

## 9. Check HTTPS

From your laptop:

```powershell
curl.exe -sI https://jobradar.duckdns.org
```

Expect `HTTP/1.1 200` (or `HTTP/2 200`) and headers such as `strict-transport-security` and
`content-security-policy`. Also check:

- `http://jobradar.duckdns.org` redirects to `https://`.
- `https://jobradar.duckdns.org/api/health` → `{"status":"ok"}`.
- `https://jobradar.duckdns.org/docs` → 404 (API docs are off in production).
- Browser padlock → certificate issued by Let's Encrypt.

If the certificate fails, see Troubleshooting.

## 10. Install the app on your iPhone

1. Open **Safari** (it must be Safari) → `https://jobradar.duckdns.org` → log in.
2. Tap **Share** (square with arrow) → **Add to Home Screen** → **Add**.
3. Open JobRadar from the Home Screen: it runs full-screen like an app.
4. Upload your resume, finish the setup wizard, then **Schedules → Run now** and watch
   **Runs**.
5. Optional, iOS 16.4+: **More → Settings → Notifications → Turn on for this device** (only
   works from the Home Screen app, not a Safari tab).

## Day-to-day operations

### Deploy new code

```sh
/opt/jobradar/deploy/update.sh
```

[`update.sh`](../deploy/update.sh) does `git pull --ff-only`, rebuilds images (pulling newer
base images), `docker compose up -d` (only changed containers restart; migrations run when
the api starts) and prunes old images.

### Logs

```sh
cd /opt/jobradar
docker compose logs -f api              # one service; also worker, beat, web, backup, ollama
docker compose logs --since 1h worker
docker compose ps                       # status and health
```

Logs are Docker's json-file logs, rotated at 10 MB × 3 files per container, so they can't
fill the disk. The Runs page in the app shows each agent's status and errors too.

### Where things live

| What | Where |
|---|---|
| Code and `.env` | `/opt/jobradar` |
| Database | Docker volume `jobradar_pgdata` |
| Resume uploads | volume `jobradar_uploads` |
| Embedding model cache | volume `jobradar_models` |
| HTTPS certificates | volume `jobradar_caddy_data` (keep it: re-issuing too often hits Let's Encrypt rate limits) |
| Ollama models | volume `jobradar_ollama` |
| Backups | `/opt/jobradar/backups/jobradar-YYYY-MM-DD_HHMM.sql.gz` |

### Backups

The `backup` service ([`deploy/backup.sh`](../deploy/backup.sh)) runs `pg_dump | gzip` every
night at `BACKUP_HOUR_UTC` into `/opt/jobradar/backups` and deletes dumps older than
`BACKUP_KEEP_DAYS` (14) days.

```sh
docker compose logs backup                           # "next dump at ...", "wrote ..."
docker compose run --rm backup now                   # take a backup right now
ls -lh /opt/jobradar/backups
```

**Restore** (replaces the current data with the dump):

```sh
cd /opt/jobradar
docker compose stop api worker beat                  # nothing writes during the restore
gunzip -c backups/jobradar-2026-12-01_0300.sql.gz \
  | docker compose exec -T db sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
docker compose start api worker beat
```

The dumps are made with `--clean --if-exists`, so they drop and recreate each table.

**Copy backups off the server** (a backup on the same disk doesn't survive losing the VM).
From your laptop:

```powershell
scp -r jobradar@<public-ip>:/opt/jobradar/backups ./jobradar-backups
```

Run it now and then, or schedule it on the laptop (Windows Task Scheduler). Resume files in
the `uploads` volume aren't in the dump; the parsed profile is, so they can be re-uploaded.

### DuckDNS updates

Oracle keeps a VM's public IP while the VM exists, so the DuckDNS record rarely needs
changing. With `duckdns` in `COMPOSE_PROFILES`, the `duckdns` container
([`deploy/duckdns.sh`](../deploy/duckdns.sh)) re-sends the IP every 5 minutes anyway
(`docker compose logs duckdns` should say `OK`). A cron alternative without the container:

```sh
crontab -e
# */5 * * * * . /opt/jobradar/.env && curl -fsS "https://www.duckdns.org/update?domains=$DUCKDNS_DOMAIN&token=$DUCKDNS_TOKEN&ip=" >/dev/null
```

### Local LLM fallback (`llm` profile)

With `COMPOSE_PROFILES=llm`, an Ollama container serves `qwen2.5:3b` and the app falls back to
it when Gemini fails (rate limit, outage, key problem). Why 3B and not 7B: on 4 Ampere cores
a 7B model generates roughly 2–4 tokens/s, so one judge answer (a ~1,500-token prompt plus
~200 tokens out) takes 1–2 minutes and a 50-job run could take over an hour. The 3B model is
roughly twice as fast, uses ~2 GB of RAM instead of ~5 GB, and still returns valid JSON for
this schema. To try 7B anyway: set `OLLAMA_MODEL=qwen2.5:7b` and
`LLM_FALLBACK_MODEL=ollama/qwen2.5:7b`, raise `OLLAMA_TIMEOUT_SECONDS` to 300, then
`docker compose up -d`.

---

## Troubleshooting

**`ssh: connection timed out`**: wrong IP, or the instance has no public IP (Instance →
VNIC → assign one). Port 22 is open by default in the VCN.

**`Permission denied (publickey)`**: use the key you pasted (`ssh -i ~/.ssh/id_ed25519 ...`);
for the `jobradar` user, bootstrap copied `ubuntu`'s keys, so run bootstrap first.

**Browser can't connect / times out on 80 or 443**: one of the two firewalls. Check the VCN
ingress rules (step 4) and, on the VM, `sudo iptables -L INPUT -n --line-numbers`: the
ACCEPT lines for 80/443 must come **before** the REJECT line. Re-run `bootstrap.sh` to fix.
`docker compose ps` should show `web` with `0.0.0.0:80->80/tcp, 0.0.0.0:443->443/tcp`.

**Certificate errors / `docker compose logs web` shows ACME failures**: DNS must point at the
VM (`nslookup <domain>` = public IP) and port 80 must be reachable from the internet before
Caddy can get a certificate. Fix that and `docker compose restart web`. After many failed
attempts Let's Encrypt rate-limits for a while; Caddy keeps retrying on its own.

**Login works on the laptop but not on the phone, or "logged out" immediately**: the cookie
is HTTPS-only (`COOKIE_SECURE=true`); open the `https://` address, not `http://` or the IP.

**`429 Too many failed logins`**: 5 wrong passwords from your IP within 15 minutes. Wait for
the `Retry-After` time, or `docker compose restart api` to clear it. Forgot the password?
`docker compose exec api python -m app.cli create-user you@example.com` resets it.

**`api` stays (unhealthy)**: `docker compose logs api`. Usually a migration error or a wrong
`POSTGRES_PASSWORD` (changed after the database was created: put the old value back).

**`worker` (unhealthy)**: `docker compose logs worker`; it may be busy loading models on the
first run (the healthcheck allows for that). `docker compose restart worker` if it's stuck.

**Out of memory / VM very slow**: `docker stats`. Without the `llm` profile the stack needs
~3–4 GB. On a 1 OCPU / 6 GB shape, leave `llm` off and reduce worker concurrency.

**Disk full**: `df -h`, `docker system df`. `docker image prune -a` removes unused images;
old backups are deleted after 14 days automatically.

**Shortcut returns 401**: the API token expired or was mistyped; create a new one with
`create-api-token`.

**`ollama-pull` failed**: `docker compose logs ollama-pull`; re-run it with
`docker compose up ollama-pull`.
