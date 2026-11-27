# Two targets from one file:
#   app     (default) API and Beat: Python and the dependencies only
#   worker  the same plus headless Chromium for the Career-Page Reader (Playwright). Only
#           the worker renders careers pages, so only its image carries the browser
#           (~400 MB); one Celery queue, no extra service to run.
FROM python:3.12-slim AS app

COPY --from=ghcr.io/astral-sh/uv:0.5 /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

# Install dependencies first (cached layer), then copy the code.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY . .

# Folders for the named volumes, created here so the volumes are owned by the app user.
RUN useradd --create-home app \
    && mkdir -p /app/uploads /home/app/.cache/huggingface \
    && chown -R app /app /home/app/.cache
USER app

EXPOSE 8000
# --proxy-headers + --forwarded-allow-ips: trust X-Forwarded-For from Caddy so the login
# rate limit sees the phone's IP, not Caddy's. Safe because only Caddy can reach port 8000.
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips='*'"]

FROM app AS worker
# Playwright's Chromium and the system libraries it needs. Playwright ships Chromium for
# linux/arm64 too, so this works on the Oracle Ampere VM. Installed as root into a shared
# path, then the worker runs as the unprivileged `app` user again.
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
USER root
# Playwright's own Node runtime needs libatomic1 before it can install anything; the slim
# image doesn't have it (found in the M9 Docker check).
RUN apt-get update     && apt-get install -y --no-install-recommends libatomic1     && playwright install --with-deps --only-shell chromium     && chmod -R a+rX /ms-playwright     && rm -rf /var/lib/apt/lists/*
USER app
