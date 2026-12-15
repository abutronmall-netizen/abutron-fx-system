#!/usr/bin/env bash
# Explicit root-initiated PRIVATE V7 controlled restart + same-code rollback drill.
# No server reboot, OS package update, public Caddy modification, email,
# customer writes, broker execution, or payment mutations.
set -Eeuo pipefail
umask 077
TARGET=/opt/abutron/v7/backend/app/main.py
SERVICE=abutron-v7-api.service
OLD_HASH=59bb4ba67fad43b832f18b060ef9a0631f33bcd036cfdfdbf1e9fe5f986f7169
BACKUP=/root/abutron-v7-drill-recovery-original-20261022.py
LOCK=/run/lock/abutron-v7-code-drill.lock
TMP=''
ROLLBACK_NEEDED=0
COMPLETED=0
SAVED_CADDY_HASH=''

stop_fail() {
  exit_code=$?
  trap - EXIT INT TERM
  if [ -n "$TMP" ]; then rm -f -- "$TMP"; fi
  if [ "$ROLLBACK_NEEDED" -eq 1 ] && [ "$COMPLETED" -eq 0 ] && [ -f "$BACKUP" ]; then
    echo "V7_PRIVATE_DRILL_FAILED_RESTORING_PINNED_GOOD_SOURCE"
    if [ "$(sha256sum "$BACKUP" | cut -d' ' -f1)" = "$OLD_HASH" ]; then
      restore_temp="$(mktemp /opt/abutron/v7/backend/app/.drill_emergency_restore_XXXXXXXX.py)"
      install -o root -g root -m 0644 "$BACKUP" "$restore_temp" &&
        mv -f "$restore_temp" "$TARGET" &&
        systemctl restart "$SERVICE" || echo "EMERGENCY_RESTORE_REQUIRES_MANUAL_CHECK"
    else
      echo "ROOT_BACKUP_HASH_INVALID_MANUAL_CHECK_REQUIRED"
    fi
  fi
  exit "$exit_code"
}
trap stop_fail EXIT
trap 'exit 120' INT TERM

if [ "$(id -u)" -ne 0 ]; then echo "ROOT_BITVISE_REQUIRED"; exit 1; fi
exec 9>"$LOCK"
flock -n 9 || { echo "ANOTHER_DRILL_RUNNING_ABORT"; exit 1; }

test "$(stat -c '%a %U:%G' "$TARGET")" = "644 root:root" ||
  { echo "LIVE_CODE_OWNER_MODE_MISMATCH_ABORT"; exit 1; }
test "$(sha256sum "$TARGET" | cut -d' ' -f1)" = "$OLD_HASH" ||
  { echo "LIVE_CODE_HASH_UNRECOGNIZED_ABORT"; exit 1; }
test ! -e "$BACKUP" || { echo "DRILL_BACKUP_ALREADY_EXISTS_ABORT"; exit 1; }
for unit in caddy.service postgresql.service redis-server.service "$SERVICE" abutron-v7-backup.timer; do
  systemctl is-active --quiet "$unit" || { echo "REQUIRED_SERVICE_DOWN"; exit 1; }
done
systemctl is-enabled --quiet "$SERVICE" || { echo "PRIVATE_V7_API_NOT_ENABLED"; exit 1; }

http() {
  curl -sS --connect-timeout 2 --max-time 7 -o /dev/null -w '%{http_code}' "$@"
}
guard() {
  got="$(http "$@")" || { echo "HTTP_PROBE_TRANSPORT_FAILURE"; exit 1; }
  if [ "$got" != "$EXPECT" ]; then
    echo "HTTP_PROBE_FAILED expected=$EXPECT actual=$got"
    exit 1
  fi
}
EXPECT=503
guard https://api.abutronfx.online/
EXPECT=200
guard https://abutronfx.online/
guard http://127.0.0.1:18110/health/ready
EXPECT=401
guard http://127.0.0.1:18110/api/v1/me
EXPECT=423
guard -X POST http://127.0.0.1:18110/api/v1/internal/billing/payment-confirmed
guard -X PUT http://127.0.0.1:18110/api/v1/devices
SAVED_CADDY_HASH="$(sha256sum /etc/caddy/Caddyfile | cut -d' ' -f1)"

# User's prior independent laptop restore is verified only for clean V7 baseline.
# The approved release store MUST contain no actual customer/financial records
# before this maintenance rehearsal. Read-only local peer-auth database probe.
DB_COUNT="$(runuser -u postgres -- /usr/bin/psql -X -A -t -v ON_ERROR_STOP=1 -d abutron_v7_release_store -c \
 "SELECT (SELECT count(*) FROM public.customers) + (SELECT count(*) FROM public.trading_accounts) + (SELECT count(*) FROM public.payments) + (SELECT count(*) FROM public.subscriptions)")"
test "$DB_COUNT" = 0 || { echo "NONEMPTY_RELEASE_STORE_ABORT"; exit 1; }

install -o root -g root -m 0600 "$TARGET" "$BACKUP"
test "$(sha256sum "$BACKUP" | cut -d' ' -f1)" = "$OLD_HASH" ||
  { echo "ROOT_RECOVERY_BACKUP_HASH_FAILED"; exit 1; }

# Controlled failure simulation: deliberately invalid candidate is REJECTED
# without replacing the native service's safe running code.
BAD="$(mktemp /root/abutron-v7-drill-invalid_XXXXXXXX.py)"
printf 'def deliberately_invalid(\n' > "$BAD"
if /usr/bin/python3 -m py_compile "$BAD" >/dev/null 2>&1; then
  rm -f "$BAD"
  echo "INVALID_CANDIDATE_WAS_NOT_REJECTED"
  exit 1
fi
rm -f "$BAD"
echo "V7_INVALID_CANDIDATE_FAIL_CLOSED_PREFLIGHT_PASS"

wait_private() {
  ready=000
  for n in $(seq 1 35); do
    ready="$(curl -s --connect-timeout 2 --max-time 3 -o /dev/null -w '%{http_code}' http://127.0.0.1:18110/health/ready || :)"
    [ "$ready" = 200 ] && break
    sleep 1
  done
  [ "$ready" = 200 ] || { echo "V7_PRIVATE_API_NOT_READY_AFTER_RESTART"; exit 1; }
  systemctl is-active --quiet "$SERVICE" || { echo "API_SYSTEMD_FAILED"; exit 1; }
  EXPECT=401
  guard http://127.0.0.1:18110/api/v1/me
  EXPECT=404
  guard http://127.0.0.1:18110/docs
  EXPECT=423
  guard -X POST http://127.0.0.1:18110/api/v1/internal/billing/payment-confirmed
  guard -X POST http://127.0.0.1:18110/api/v1/accounts/<num>-0000-0000-0000-000000000001/disable
  guard -X PUT http://127.0.0.1:18110/api/v1/devices
  guard -X POST http://127.0.0.1:18110/api/v1/admin/brokers
  EXPECT=503
  guard https://api.abutronfx.online/
  [ "$(sha256sum "$TARGET" | cut -d' ' -f1)" = "$OLD_HASH" ] ||
    { echo "NATIVE_API_CODE_HASH_CHANGED_DURING_DRILL"; exit 1; }
  [ "$(sha256sum /etc/caddy/Caddyfile | cut -d' ' -f1)" = "$SAVED_CADDY_HASH" ] ||
    { echo "CADDYFILE_CHANGED_DURING_DRILL"; exit 1; }
}

# Stage identical tested code with a safe atomic replacement, restart the
# private API, then rehearse restore from root-owned original source. NEVER
# restore the older unguarded October 21 main.py.
TMP="$(mktemp /opt/abutron/v7/backend/app/.drill_atomic_candidate_XXXXXXXX.py)"
install -o root -g root -m 0644 "$BACKUP" "$TMP"
test "$(sha256sum "$TMP" | cut -d' ' -f1)" = "$OLD_HASH"
ROLLBACK_NEEDED=1
mv -f "$TMP" "$TARGET"
TMP=''
systemctl restart "$SERVICE"
wait_private
echo "V7_NATIVE_PRIVATE_SYSTEMD_RESTART_PASS"

TMP="$(mktemp /opt/abutron/v7/backend/app/.drill_atomic_restore_XXXXXXXX.py)"
install -o root -g root -m 0644 "$BACKUP" "$TMP"
test "$(sha256sum "$TMP" | cut -d' ' -f1)" = "$OLD_HASH"
mv -f "$TMP" "$TARGET"
TMP=''
systemctl restart "$SERVICE"
wait_private
echo "V7_NATIVE_PRIVATE_SAME_CODE_ROLLBACK_REHEARSAL_PASS"
COMPLETED=1
echo "V7_PRIVATE_API_TWO_RESTARTS_PASS; PUBLIC_API_STILL_503"
echo "NO_FAILED_LIVE_CODE_INJECTED; NO_OS_REBOOT; FULL_DR_GATE_REQUIRES_REVIEW"
