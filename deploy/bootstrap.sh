#!/usr/bin/env bash
# One-time setup of a fresh Oracle Cloud Ubuntu 22.04/24.04 VM (arm64 or amd64).
# Run as the default `ubuntu` user:
#   curl -fsSLO https://raw.githubusercontent.com/<you>/jobradar/main/deploy/bootstrap.sh
#   less bootstrap.sh                       # read it first
#   sudo bash bootstrap.sh https://github.com/<you>/jobradar.git
#
# What it does (safe to run again):
#   1. opens ports 80/443 in the VM's own firewall (Oracle images block them by default)
#   2. installs Docker Engine + the compose plugin from Docker's apt repository
#   3. creates the `jobradar` deploy user (in the docker group, same SSH keys as ubuntu)
#   4. clones the repo to /opt/jobradar and creates .env from .env.example
# It does NOT start the app: fill in .env first (see docs/deploy-oracle.md).
set -euo pipefail

REPO_URL=${1:?usage: sudo bash bootstrap.sh <git repo url>}
DEPLOY_USER=${DEPLOY_USER:-jobradar}
APP_DIR=${APP_DIR:-/opt/jobradar}

if [ "$(id -u)" -ne 0 ]; then
    echo "Run with sudo." >&2
    exit 1
fi
export DEBIAN_FRONTEND=noninteractive

echo "==> 1/4 Firewall: allow HTTP and HTTPS"
# Oracle's Ubuntu images ship iptables rules (saved in /etc/iptables/rules.v4) that end in
# REJECT for everything except SSH. Insert ACCEPT rules at the top of INPUT and save them so
# they survive reboots. Done before Docker is installed, so Docker's own rules aren't saved.
# The VCN security list in the Oracle console must ALSO allow 80/443 (see the runbook).
apt-get update -q
apt-get install -y -q iptables-persistent
for port in 80 443; do
    iptables -C INPUT -p tcp --dport "$port" -m conntrack --ctstate NEW -j ACCEPT 2>/dev/null ||
        iptables -I INPUT 1 -p tcp --dport "$port" -m conntrack --ctstate NEW -j ACCEPT
done
iptables -C INPUT -p udp --dport 443 -j ACCEPT 2>/dev/null ||
    iptables -I INPUT 1 -p udp --dport 443 -j ACCEPT # HTTP/3
netfilter-persistent save

echo "==> 2/4 Docker Engine + compose plugin"
if ! command -v docker >/dev/null; then
    apt-get install -y -q ca-certificates curl git
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
    chmod a+r /etc/apt/keyrings/docker.asc
    # shellcheck disable=SC1091
    codename=$(. /etc/os-release && echo "$VERSION_CODENAME")
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] \
https://download.docker.com/linux/ubuntu $codename stable" >/etc/apt/sources.list.d/docker.list
    apt-get update -q
    apt-get install -y -q docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
systemctl enable --now docker
docker --version
docker compose version

echo "==> 3/4 Deploy user: $DEPLOY_USER"
if ! id "$DEPLOY_USER" >/dev/null 2>&1; then
    adduser --disabled-password --gecos "" "$DEPLOY_USER" # SSH key login only, no password
fi
usermod -aG docker "$DEPLOY_USER" # note: the docker group is effectively root on this VM
install -d -m 700 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "/home/$DEPLOY_USER/.ssh"
if [ -f /home/ubuntu/.ssh/authorized_keys ]; then
    install -m 600 -o "$DEPLOY_USER" -g "$DEPLOY_USER" \
        /home/ubuntu/.ssh/authorized_keys "/home/$DEPLOY_USER/.ssh/authorized_keys"
fi

echo "==> 4/4 Code in $APP_DIR"
if [ ! -d "$APP_DIR/.git" ]; then
    git clone "$REPO_URL" "$APP_DIR"
fi
if [ ! -f "$APP_DIR/.env" ]; then
    cp "$APP_DIR/.env.example" "$APP_DIR/.env"
    # A random database password, so the example value never reaches a server.
    sed -i "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$(openssl rand -hex 24)|" "$APP_DIR/.env"
fi
mkdir -p "$APP_DIR/backups"
chown -R "$DEPLOY_USER:$DEPLOY_USER" "$APP_DIR"
chmod 600 "$APP_DIR/.env"

cat <<DONE

Done. Next:
  1. ssh $DEPLOY_USER@<this VM's IP>
  2. nano $APP_DIR/.env       # SITE_ADDRESS, GEMINI_API_KEY, DuckDNS, ... (see the runbook)
  3. cd $APP_DIR && docker compose up -d --build
DONE
