#!/usr/bin/env bash
# One-time guarded V7 PRIVATE API code update. NEVER modifies Caddy/public
# routes, real trading, payments, PostgreSQL/Redis data, secrets or backups.
# Installs the reviewed fail-closed "read-only except auth" backend main.py.
set -Eeuo pipefail
umask 077

SOURCE=/home/dcagent/abutron-recovery/staging/frontend-builds/backend-v7-rebuild/app/main.py
TARGET=/opt/abutron/v7/backend/app/main.py
EXPECTED_SOURCE=59bb4ba67fad43b832f18b060ef9a0631f33bcd036cfdfdbf1e9fe5f986f7169
EXPECTED_OLD=dcfdebcbe8dadf06e8ac1ad2a6bab87bae10ed73de<num>c75dee<num>c
SAVE=/root/abutron-v7-main-before-readonly-guard-20261022.py
UNIT=abutron-v7-api.service
OLD_OWNER="$(stat -c '%u' "$TARGET")"
OLD_GROUP="$(stat -c '%g' "$TARGET")"
OLD_MODE="$(stat -c '%a' "$TARGET")"
NEW_TMP=''
ARMED=0
COMMITTED=0

cleanup() {
    result=$?
    if [ -n "$NEW_TMP" ]; then rm -f "$NEW_TMP"; fi
    if [ "$COMMITTED" != 1 ]; then
        if [ "$ARMED" = 1 ] && [ -f "$SAVE" ]; then
            echo "PRIVATE_API_UPDATE_FAILED_REVERTING_PREVIOUS_CODE" >&2
            install -o "$OLD_OWNER" -g "$OLD_GROUP" -m "$OLD_MODE" "$SAVE" "$TARGET"
            systemctl restart "$UNIT" || :
            curl -sS --connect-timeout 2 --max-time 6 -o /dev/null \
                -w 'ROLLBACK_PRIVATE_HEALTH_HTTP=%{http_code}\n' \
                http://127.0.0.1:18110/health/ready || :
        fi
    fi
    exit "$result"
}
trap cleanup EXIT

if [ "$(id -u)" -ne 0 ]; then echo "BITVISE_ROOT_REQUIRED"; exit 1; fi
test "$(stat -c '%a %U:%G' /etc/abutron)" = "700 root:root"
test "$(stat -c '%a %U:%G' "$TARGET")" = "644 root:root"
test "$(sha256sum "$SOURCE" | cut -d' ' -f1)" = "$EXPECTED_SOURCE" || {
    echo "REVIEWED_SOURCE_HASH_MISMATCH"; exit 1;
}
test "$(sha256sum "$TARGET" | cut -d' ' -f1)" = "$EXPECTED_OLD" || {
    echo "LIVE_CODE_CHANGED_REFUSE_TO_OVERWRITE"; exit 1;
}
test ! -e "$SAVE" || { echo "BACKUP_ALREADY_EXISTS_ABORT"; exit 1; }
systemctl is-active --quiet "$UNIT"
systemctl is-active --quiet postgresql
systemctl is-active --quiet redis-server
systemctl is-active --quiet caddy

public_before="$(curl --silent --show-error --connect-timeout 3 --max-time 9 -o /dev/null -w '%{http_code}' https://api.abutronfx.online/)"
test "$public_before" = 503 || { echo "PUBLIC_API_UNEXPECTEDLY_OPEN"; exit 1; }
ready_before="$(curl --silent --show-error --connect-timeout 2 --max-time 5 -o /dev/null -w '%{http_code}' http://127.0.0.1:18110/health/ready)"
test "$ready_before" = 200 || { echo "PRIVATE_API_NOT_READY_BEFORE_INSTALL"; exit 1; }

install -o root -g root -m 0600 "$TARGET" "$SAVE"
test "$(sha256sum "$SAVE" | cut -d' ' -f1)" = "$EXPECTED_OLD"
NEW_TMP="$(mktemp /opt/abutron/v7/backend/app/.main_readonly_new_XXXXXXXX.py)"
install -o root -g root -m 0644 "$SOURCE" "$NEW_TMP"
test "$(sha256sum "$NEW_TMP" | cut -d' ' -f1)" = "$EXPECTED_SOURCE"
mv -f "$NEW_TMP" "$TARGET"
NEW_TMP=''
ARMED=1
systemctl restart "$UNIT"
for attempt in $(seq 1 24); do
    if [ "$(curl --silent --connect-timeout 2 --max-time 3 -o /dev/null -w '%{http_code}' http://127.0.0.1:18110/health/ready || :)" = 200 ]; then
        break
    fi
    sleep 1
done
test "$(systemctl is-active "$UNIT")" = active || { echo "PRIVATE_API_RESTART_FAILED"; exit 1; }
test "$(curl --silent --connect-timeout 2 --max-time 4 -o /dev/null -w '%{http_code}' http://127.0.0.1:18110/health/ready)" = 200 || {
    echo "API_NOT_READY_AFTER_RESTART"; exit 1;
}
probe() {
    method="$1"; path="$2"; want="$3"
    code="$(curl --silent --connect-timeout 2 --max-time 6 -X "$method" -o /dev/null -w '%{http_code}' "http://127.0.0.1:18110$path")" || {
        echo "GUARD_PROBE_TRANSPORT_FAILED"; exit 1;
    }
    if [ "$code" != "$want" ]; then echo "GUARD_PROBE_FAILED method=$method path=$path code=$code want=$want"; exit 1; fi
}
probe GET /api/v1/me 401
probe GET /docs 404
probe POST /api/v1/internal/billing/payment-confirmed 423
probe POST /api/v1/accounts/<num>-0000-0000-0000-000000000001/disable 423
probe PUT /api/v1/devices 423
probe POST /api/v1/admin/brokers 423
probe PATCH /api/v1/notifications/<num>-0000-0000-0000-000000000001/read 423
test "$(sha256sum "$TARGET" | cut -d' ' -f1)" = "$EXPECTED_SOURCE"

public_after="$(curl --silent --show-error --connect-timeout 3 --max-time 9 -o /dev/null -w '%{http_code}' https://api.abutronfx.online/)"
test "$public_after" = 503 || { echo "PUBLIC_LOCK_GUARD_FAILED"; exit 1; }
COMMITTED=1
echo "V7_NATIVE_READONLY_MUTATION_GUARD_INSTALLED"
echo "PRIVATE_RESTART_PASS ready=200 auth=401 docs=404 mutations=423 public_api=503"
echo "OLD_ROOT_BACKUP_PRESERVED; PUBLIC_CADDY_UNCHANGED"
echo "HUMAN_MAILBOX/INDEPENDENT_SECURITY/ROLLBACK_CERTIFICATION STILL PENDING"
