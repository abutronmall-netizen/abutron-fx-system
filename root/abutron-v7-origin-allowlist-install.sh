#!/usr/bin/env bash
# Root-only private API origin-allowlist repair. NEVER changes public Caddy,
# payment/trading APIs, user records, data, or cloud infrastructure.
set -Eeuo pipefail
umask 077
LIVE=/opt/abutron/v7/backend/app/config.py
NEW=/home/dcagent/abutron-recovery/staging/frontend-builds/backend-v7-rebuild/app/config.py
EXPECTED_OLD=25e7bf0e3dcb5ec92dc51c2c7fa9fe539dd4dbfaf855e1dd0aa0cba8cbd5d5cb
EXPECTED_NEW=fff3a<num>a10a13ee989036314900fdae<num>eda8ca8421d17a6be62
EXPECTED_MAIN=59bb4ba67fad43b832f18b060ef9a0631f33bcd036cfdfdbf1e9fe5f986f7169
BACKUP=/root/abutron-v7-config-pre-origin-allowlist-20261022.py
SERVICE=abutron-v7-api.service
DIR=/opt/abutron/v7/backend/app
NEW_TMP=''
ARMED=0
GOOD=0

recover() {
    result=$?
    trap - EXIT
    if [ -n "$NEW_TMP" ]; then rm -f "$NEW_TMP"; fi
    if [ "$ARMED" -eq 1 ] && [ "$GOOD" -eq 0 ] && [ -f "$BACKUP" ]; then
        echo 'PRIVATE_ORIGIN_PATCH_FAILED_RESTORING_PREVIOUS_ROOT_CONFIG'
        if [ "$(sha256sum "$BACKUP" | cut -d' ' -f1)" = "$EXPECTED_OLD" ]; then
            install -o root -g root -m 0644 "$BACKUP" "$LIVE"
            systemctl restart "$SERVICE" || :
        fi
    fi
    exit "$result"
}
trap recover EXIT

[ "$(id -u)" = 0 ] || { echo ROOT_BITVISE_REQUIRED; exit 1; }
[ ! -e "$BACKUP" ] || { echo PREVIOUS_ROOT_BACKUP_EXISTS_ABORT; exit 1; }
[ "$(stat -c '%a %U:%G' "$LIVE")" = '644 root:root' ] || {
    echo LIVE_CONFIG_MODE_CHANGED_ABORT; exit 1;
}
[ "$(sha256sum "$LIVE" | cut -d' ' -f1)" = "$EXPECTED_OLD" ] || {
    echo LIVE_CONFIG_HASH_CHANGED_ABORT; exit 1;
}
[ "$(sha256sum "$NEW" | cut -d' ' -f1)" = "$EXPECTED_NEW" ] || {
    echo REVIEWED_CONFIG_HASH_CHANGED_ABORT; exit 1;
}
[ "$(sha256sum "$DIR/main.py" | cut -d' ' -f1)" = "$EXPECTED_MAIN" ] || {
    echo LIVE_READONLY_MAIN_CHANGED_ABORT; exit 1;
}
for unit in caddy.service postgresql.service redis-server.service "$SERVICE" abutron-v7-backup.timer; do
    systemctl is-active --quiet "$unit" || { echo SERVICE_DOWN_ABORT; exit 1; }
done
probe() {
    expect="$1"; shift
    found="$(curl --silent --show-error --connect-timeout 2 --max-time 7 \
        -o /dev/null -w '%{http_code}' "$@")" || { echo PROBE_TRANSPORT_FAIL; exit 1; }
    [ "$found" = "$expect" ] || {
        echo "PROBE_MISMATCH expected=$expect actual=$found"; exit 1;
    }
}
probe 503 https://api.abutronfx.online/
probe 200 http://127.0.0.1:18110/health/ready
install -o root -g root -m 0600 "$LIVE" "$BACKUP"
[ "$(sha256sum "$BACKUP" | cut -d' ' -f1)" = "$EXPECTED_OLD" ]
NEW_TMP="$(mktemp "$DIR/.v7_origin_verified_XXXXXXXX.py")"
install -o root -g root -m 0644 "$NEW" "$NEW_TMP"
[ "$(sha256sum "$NEW_TMP" | cut -d' ' -f1)" = "$EXPECTED_NEW" ]
mv -f "$NEW_TMP" "$LIVE"
NEW_TMP=''
ARMED=1
systemctl restart "$SERVICE"
ready=0
for i in $(seq 1 24); do
    if [ "$(curl -s --connect-timeout 2 --max-time 3 -o /dev/null \
        -w '%{http_code}' http://127.0.0.1:18110/health/ready || :)" = 200 ]; then
        ready=1; break
    fi
    sleep 1
done
[ "$ready" = 1 ] || { echo PRIVATE_API_NOT_READY; exit 1; }
probe 401 http://127.0.0.1:18110/api/v1/me
probe 404 http://127.0.0.1:18110/docs
probe 423 -X PUT http://127.0.0.1:18110/api/v1/devices
probe 423 -X POST http://127.0.0.1:18110/api/v1/internal/billing/payment-confirmed
probe 503 https://api.abutronfx.online/
# Ensure malicious Origin is not explicitly authorized by the private API.
origin_head="$(curl -sS -D - -o /dev/null --connect-timeout 2 --max-time 6 \
    -X OPTIONS -H 'Origin: https://evil-abutronfx.online' \
    -H 'Access-Control-Request-Method: POST' \
    http://127.0.0.1:18110/api/v1/auth/register)"
if printf '%s\n' "$origin_head" | grep -iq '^access-control-allow-origin:'; then
    echo FOREIGN_ORIGIN_WAS_AUTHORIZED_ABORT; exit 1;
fi
[ "$(sha256sum "$LIVE" | cut -d' ' -f1)" = "$EXPECTED_NEW" ]
[ "$(sha256sum "$DIR/main.py" | cut -d' ' -f1)" = "$EXPECTED_MAIN" ]
GOOD=1
echo 'V7_NATIVE_FIRST_PARTY_ORIGIN_POLICY_INSTALLED'
echo 'PRIVATE_READY_200 AUTH_401 MUTATIONS_423 PUBLIC_API_503 FOREIGN_ORIGIN_DENIED'
echo 'OLD_ROOT_CONFIG_PRESERVED; PUBLIC_CADDY_UNCHANGED'
echo 'INDEPENDENT_SECURITY_AND_HISTORICAL_DATA_DR_STILL_PENDING'
