#!/usr/bin/env bash
# Deploy the latest code: pull, rebuild, restart changed containers, clean old images.
# Run on the server as the deploy user, from anywhere:  /opt/jobradar/deploy/update.sh
# Database migrations run automatically when the api container starts.
set -euo pipefail

cd "$(dirname "$0")/.."

git pull --ff-only
docker compose build --pull
docker compose up -d --remove-orphans
docker image prune -f
docker compose ps
