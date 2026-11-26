#!/usr/bin/env bash
# Run on a fresh Ubuntu Always Free VM after the project is at /opt/manabot/app
# and .env is already installed as /opt/manabot/app/.env (mode 600, owner manabot).
set -euo pipefail

APP=/opt/manabot/app
if [[ ! -d "$APP" ]]; then
  echo "Expected project at $APP" >&2
  exit 1
fi
if [[ ! -f "$APP/.env" ]]; then
  echo "Missing $APP/.env — scp it from your laptop first" >&2
  exit 1
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y python3 python3-venv python3-pip git

id manabot &>/dev/null || useradd --system --create-home --home-dir /opt/manabot manabot
mkdir -p "$APP/data"
chown -R manabot:manabot /opt/manabot
chmod 600 "$APP/.env" || true

sudo -u manabot bash -lc "cd '$APP' && python3 -m venv .venv && .venv/bin/pip install -U pip && .venv/bin/pip install -e ."

install -m 644 "$APP/deploy/manabot.service" /etc/systemd/system/manabot.service
systemctl daemon-reload
systemctl enable --now manabot
systemctl --no-pager status manabot || true
echo
echo "OK. From your laptop: ssh -L 8787:127.0.0.1:8787 ubuntu@VM_IP"
echo "Then open http://127.0.0.1:8787/"
