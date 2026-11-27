#!/bin/sh
# Points DUCKDNS_DOMAIN.duckdns.org at this server's public IP, every 5 minutes.
# Runs inside the `duckdns` container (profile "duckdns"). DuckDNS detects the IP itself
# when `ip=` is empty. The token is never printed.
set -u

if [ -z "${DUCKDNS_DOMAIN:-}" ] || [ -z "${DUCKDNS_TOKEN:-}" ]; then
    echo "duckdns: DUCKDNS_DOMAIN or DUCKDNS_TOKEN is empty in .env; nothing to do" >&2
    while true; do sleep 3600; done # stay up quietly instead of restarting in a loop
fi

while true; do
    answer=$(curl -fsS --max-time 30 \
        "https://www.duckdns.org/update?domains=${DUCKDNS_DOMAIN}&token=${DUCKDNS_TOKEN}&ip=" \
        2>/dev/null || echo "ERROR")
    echo "duckdns: $(date -u '+%Y-%m-%d %H:%M') ${DUCKDNS_DOMAIN}.duckdns.org -> ${answer}"
    sleep 300
done
