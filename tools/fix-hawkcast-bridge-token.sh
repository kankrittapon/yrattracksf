#!/usr/bin/env bash
# Fixes the malformed HAWKCAST_BRIDGE_TOKEN Environment= line in
# /etc/systemd/system/hawkcast-bridge.service.
#
# Background: the bridge's own ingest endpoint (hawkcast-bridge-v2.1/
# hawkcast_bridge.py, /api/hawkcast/ingest) checks a token read from
# HAWKCAST_BRIDGE_TOKEN, but that variable was never actually set in the
# systemd unit - there was only a malformed bare-value `Environment=` line
# with no `KEY=` prefix (likely the corrupted remnant of this same
# variable, but not certain enough to reuse its value - see README.md /
# session report). hawkcast_bridge.py now refuses to start at all when
# HAWKCAST_BRIDGE_TOKEN is unset (fail-closed, not fail-open), so the
# service cannot come back up until this is fixed.
#
# This script must be run manually with sudo - it was not run automatically
# because this session had no interactive sudo/TTY access. It generates a
# brand-new random token (does not reuse the old malformed value, which is
# not confirmed to still be secret/valid) and never prints it.
#
# Usage:
#   sudo tools/fix-hawkcast-bridge-token.sh
#
# After running, you must also configure the SAME token value in whatever
# holds the Hawkcast browser extension's bridge configuration (the
# extension sends this token to the bridge) - see README.md "Hawkcast
# Integration" for where that lives. This script only updates the
# server-side systemd unit.
#
# Does NOT start hawkcast-bridge. Run `systemctl daemon-reload` only.

set -euo pipefail

UNIT_PATH="/etc/systemd/system/hawkcast-bridge.service"

if [[ $EUID -ne 0 ]]; then
  echo "Must be run with sudo (needs to write $UNIT_PATH)." >&2
  exit 1
fi

if [[ ! -f "$UNIT_PATH" ]]; then
  echo "Unit file not found at $UNIT_PATH - aborting." >&2
  exit 1
fi

TOKEN="$(openssl rand -hex 32)"

python3 - "$UNIT_PATH" "$TOKEN" <<'PYEOF'
import sys

unit_path, token = sys.argv[1], sys.argv[2]

with open(unit_path) as f:
    lines = f.readlines()

out = []
for line in lines:
    stripped = line.strip()
    # Drop the malformed bare-value Environment= line (no KEY= after the prefix).
    if stripped.startswith("Environment=") and "=" not in stripped[len("Environment="):]:
        continue
    # Drop any existing HAWKCAST_BRIDGE_TOKEN line so this script is
    # idempotent (safe to re-run to rotate the token later).
    if stripped.startswith("Environment=HAWKCAST_BRIDGE_TOKEN="):
        continue
    out.append(line)

final = []
inserted = False
for line in out:
    final.append(line)
    if line.strip().startswith("WorkingDirectory=") and not inserted:
        final.append(f"Environment=HAWKCAST_BRIDGE_TOKEN={token}\n")
        inserted = True

if not inserted:
    print("Could not find WorkingDirectory= line - aborting without writing.", file=sys.stderr)
    sys.exit(1)

with open(unit_path, "w") as f:
    f.writelines(final)

print("hawkcast-bridge.service updated: malformed line removed, HAWKCAST_BRIDGE_TOKEN set.")
print("Token value was not printed. Copy it into the extension's bridge config separately:")
PYEOF

echo "  (re-run: sudo cat $UNIT_PATH | grep HAWKCAST_BRIDGE_TOKEN  -- only if you need to read it back once)"
echo
echo "Next steps:"
echo "  1. sudo systemctl daemon-reload"
echo "  2. Configure the same token in the Hawkcast extension's bridge settings"
echo "  3. Do NOT start hawkcast-bridge until the extension side is confirmed"
