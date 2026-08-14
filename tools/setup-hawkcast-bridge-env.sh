#!/usr/bin/env bash
# Moves the Hawkcast bridge's server-side secret out of the world-readable
# systemd unit and into a root-only EnvironmentFile, using the SAME token
# already written to backend/.env's HAWKCAST_INTERNAL_TOKEN this session
# (so Bridge->Backend auth matches on both sides without ever printing the
# value or requiring you to copy/paste it).
#
# Replaces the old bare-value HAWKCAST_BRIDGE_TOKEN Environment= line
# entirely - Extension->Bridge is now tokenless by design (see
# hawkcast-bridge-v2.1/hawkcast_bridge.py's module docstring and
# README.md "Hawkcast Bridge"), so there is nothing to migrate for that
# leg. This script only handles the remaining Bridge->Backend secret
# (HAWKCAST_YRAT_TOKEN / HAWKCAST_INTERNAL_TOKEN).
#
# Must be run with sudo (needs to write /etc/hawkcast-bridge.env and the
# systemd unit). Does NOT start the service.
#
# Usage:
#   sudo tools/setup-hawkcast-bridge-env.sh
#
# After running:
#   sudo systemctl daemon-reload
#   sudo systemctl restart hawkcast-bridge
#   systemctl status hawkcast-bridge --no-pager

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND_ENV="$REPO_ROOT/backend/.env"
UNIT_PATH="/etc/systemd/system/hawkcast-bridge.service"
SECRET_ENV_PATH="/etc/hawkcast-bridge.env"
TAILSCALE_IP="$(tailscale ip -4 2>/dev/null || true)"

if [[ $EUID -ne 0 ]]; then
  echo "Must be run with sudo (needs to write $UNIT_PATH and $SECRET_ENV_PATH)." >&2
  exit 1
fi

if [[ ! -f "$BACKEND_ENV" ]]; then
  echo "Cannot find $BACKEND_ENV - aborting." >&2
  exit 1
fi

TOKEN="$(grep -m1 '^HAWKCAST_INTERNAL_TOKEN=' "$BACKEND_ENV" | cut -d= -f2- | tr -d '\r')"
if [[ -z "$TOKEN" ]]; then
  echo "HAWKCAST_INTERNAL_TOKEN is empty in $BACKEND_ENV - aborting." >&2
  exit 1
fi

if [[ -z "$TAILSCALE_IP" ]]; then
  echo "Could not determine this host's Tailscale IPv4 address (tailscale ip -4 failed)." >&2
  echo "Refusing to guess a bind address - re-run once 'tailscale ip -4' works, or edit" >&2
  echo "the generated unit's --host value manually before starting the service." >&2
  exit 1
fi

umask 077
cat > "$SECRET_ENV_PATH" <<EOF
HAWKCAST_YRAT_URL=http://127.0.0.1:8000/internal/hawkcast/ingest
HAWKCAST_YRAT_TOKEN=$TOKEN
EOF
chown root:root "$SECRET_ENV_PATH"
chmod 600 "$SECRET_ENV_PATH"
echo "Wrote $SECRET_ENV_PATH (mode 600, root:root). Token value not printed."

cat > "$UNIT_PATH" <<EOF
[Unit]
Description=Hawkcast Extension Bridge
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=kanfullbuster
WorkingDirectory=/home/kanfullbuster/sailfish-race-intelligence/hawkcast-bridge-v2.1
EnvironmentFile=$SECRET_ENV_PATH
ExecStart=/home/kanfullbuster/sailfish-race-intelligence/hawkcast-bridge-v2.1/.venv/bin/uvicorn example_main:app --host $TAILSCALE_IP --port 8090
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
chmod 644 "$UNIT_PATH"
echo "Wrote $UNIT_PATH - no secrets embedded (EnvironmentFile=$SECRET_ENV_PATH)."
echo "Bridge will now bind only to this host's Tailscale interface ($TAILSCALE_IP:8090),"
echo "not 0.0.0.0 - unreachable from outside the tailnet/LAN, and never exposed via"
echo "Tailscale Funnel (Funnel only proxies :8000, unchanged by this script)."
echo
echo "Next steps:"
echo "  1. sudo systemctl daemon-reload"
echo "  2. sudo systemctl restart hawkcast-bridge"
echo "  3. systemctl status hawkcast-bridge --no-pager"
echo "  4. journalctl -u hawkcast-bridge -n 100 --no-pager"
echo "  5. Also recreate the backend container so it picks up the rotated"
echo "     HAWKCAST_INTERNAL_TOKEN already written to backend/.env:"
echo "     cd $REPO_ROOT/backend && docker compose up -d --force-recreate sailfish-collector"
