#!/usr/bin/env bash
# Abutron V7 local private API virtualenv permission repair, 2026-10-21.
# Run ONLY from the user's authorized root Bitvise shell after checksum review.
# Does NOT alter Caddy, DNS, firewall, customer data, external email or trading.
set -Eeuo pipefail
test "$(id -u)" -eq 0 || { echo "Root Bitvise shell required"; exit 1; }
SVC="abutron_v7_release_app"
VENV="/opt/abutron/v7/venv"
test -d "$VENV" || { echo "Existing V7 Python venv missing"; exit 1; }
getent group "$SVC" >/dev/null || { echo "App group missing"; exit 1; }
test "$(stat -c '%U' "$VENV")" = root || { echo "Venv owner not root"; exit 1; }
test "$(systemctl is-active postgresql)" = active
test "$(systemctl is-active redis-server)" = active
# Root owns all package code; only the dedicated service group can read/execute.
chgrp -R "$SVC" "$VENV"
chmod -R g+rX "$VENV"
chmod -R g-w "$VENV"
runuser -u "$SVC" -- "$VENV/bin/uvicorn" --version
echo "SERVICE_BINARY_ACCESS_VERIFIED"
# Start but do not persist across reboot until all guarded local checks pass.
systemctl start abutron-v7-api.service
ready=0
for n in $(seq 1 12); do
  if curl --silent --fail --connect-timeout 1 --max-time 2        http://127.0.0.1:18110/health/ready >/dev/null; then
    ready=1
    break
  fi
  sleep 1
done
if [ "$ready" != 1 ]; then
  systemctl stop abutron-v7-api.service || :
  echo "PRIVATE_API_NOT_READY — service stopped; inspect root journalctl, no public change"
  exit 1
fi
auth="$(curl -sS --connect-timeout 2 --max-time 4 -o /dev/null -w '%{http_code}'   http://127.0.0.1:18110/api/v1/me)"
finance="$(curl -sS --connect-timeout 2 --max-time 4 -o /dev/null -w '%{http_code}'   -X POST http://127.0.0.1:18110/api/v1/internal/billing/payment-confirmed)"
public="$(curl -sS --connect-timeout 2 --max-time 6 -o /dev/null -w '%{http_code}'   https://api.abutronfx.online/)"
if [ "$auth" != 401 ] || [ "$finance" != 423 ] || [ "$public" != 503 ]; then
  systemctl stop abutron-v7-api.service || :
  echo "SECURITY_ASSERTION_FAILED; private service stopped; public remains untouched"
  exit 1
fi
systemctl enable abutron-v7-api.service >/dev/null
echo "V7_PRIVATE_API_READY local_ready=200 auth=401 finance=423 public_api=503"
echo "NO PUBLIC REGISTRATION OR LIVE TRADING ENABLED"
