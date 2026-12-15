#!/usr/bin/env bash
# User-authorized controlled fresh-start V7 CUSTOMER PORTAL launch.
# Portal login/email registration/read-only view ONLY. NO trading, brokers,
# payments, admin APIs, or full original Abutron ecosystem deployment.
set -Eeuo pipefail
umask 077
SOURCE=/home/dcagent/abutron-recovery/infra/v7-release/Caddyfile.v7-fresh-start-readonly-release-20261022
EXPECTED_SOURCE_SHA=05aa64def59fb5aa634ff41246adfe08b29f1d14e58b8f88fb1d13081cacfeb1
LIVE=/etc/caddy/Caddyfile
EXPECTED_LIVE_SHA=01d0409a1d478f6d3798a37e19c840ac0aa<num>f74c485c2da7e5a20807b
OLD_BACKUP=/root/abutron-caddy-maintenance-before-v7-fresh-start-20261022
DB_AUDIT=/home/dcagent/abutron-recovery/infra/v7-release/audit_native_v7_release_db_readonly_20261022.py
DB_AUDIT_SHA=49b3f44341eda7b81cf9e50cb74b048437ebc9241ed441fb8d888c488dbaf272
EXPECTED_MAIN_SHA=59bb4ba67fad43b832f18b060ef9a0631f33bcd036cfdfdbf1e9fe5f986f7169
EXPECTED_CONFIG_SHA=fff3a<num>a10a13ee989036314900fdae<num>eda8ca8421d17a6be62
TEMP=''
ARMED=0
PASSED=0
CODE_CHANGED=0

fail() {
  result=$?
  trap - EXIT HUP INT TERM
  if [ -n "$TEMP" ]; then rm -f -- "$TEMP"; fi
  if [ "$ARMED" -eq 1 ] && [ "$PASSED" -eq 0 ]; then
    echo 'V7_FRESH_START_RELEASE_FAILED_ATTEMPTING_AUTOMATIC_MAINTENANCE_ROLLBACK'
    if [ -f "$OLD_BACKUP" ] &&
       [ "$(sha256sum "$OLD_BACKUP" | cut -d' ' -f1)" = "$EXPECTED_LIVE_SHA" ]; then
      restore="$(mktemp /etc/caddy/.Caddyfile-v7-rollback-XXXXXXXX)"
      install -o root -g root -m 0644 "$OLD_BACKUP" "$restore" &&
        mv -f "$restore" "$LIVE" &&
        /usr/bin/caddy reload --config "$LIVE" --adapter caddyfile >/dev/null 2>&1 &&
        echo 'V7_MAINTENANCE_CADDY_ROLLBACK_RELOADED' ||
        echo 'V7_CADDY_ROLLBACK_REQUIRES_IMMEDIATE_MANUAL_INTERVENTION'
    else
      echo 'V7_ROOT_MAINTENANCE_BACKUP_HASH_INVALID_MANUAL_INTERVENTION_REQUIRED'
    fi
  fi
  exit "$result"
}
trap fail EXIT
trap 'exit 130' INT TERM

if [ "$(id -u)" -ne 0 ]; then echo 'ROOT_BITVISE_REQUIRED'; exit 1; fi
exec 9>/run/lock/abutron-v7-public-readonly-release.lock
flock -n 9 || { echo 'RELEASE_ALREADY_RUNNING_ABORT'; exit 1; }

hash() { sha256sum "$1" | cut -d' ' -f1; }
[ "$(hash "$LIVE")" = "$EXPECTED_LIVE_SHA" ] ||
  { echo 'CADDY_LIVE_HASH_CHANGED_ABORT'; exit 1; }
[ "$(hash "$SOURCE")" = "$EXPECTED_SOURCE_SHA" ] ||
  { echo 'CADDY_RELEASE_SOURCE_HASH_CHANGED_ABORT'; exit 1; }
[ ! -e "$OLD_BACKUP" ] || { echo 'MAINTENANCE_BACKUP_ALREADY_EXISTS_ABORT'; exit 1; }
[ "$(hash "$DB_AUDIT")" = "$DB_AUDIT_SHA" ] ||
  { echo 'ROOT_DATABASE_AUDIT_SOURCE_CHANGED_ABORT'; exit 1; }
[ "$(hash /opt/abutron/v7/backend/app/main.py)" = "$EXPECTED_MAIN_SHA" ] ||
  { echo 'V7_LIVE_API_CODE_CHANGED_ABORT'; exit 1; }
[ "$(hash /opt/abutron/v7/backend/app/config.py)" = "$EXPECTED_CONFIG_SHA" ] ||
  { echo 'V7_LIVE_API_CONFIG_CHANGED_ABORT'; exit 1; }
[ "$(hash /var/www/abutron-v7/client/index.html)" = '7fda6cb6531cd62e5f22bc46d4b7deac88c8d4b50ba3598ad29ca2e0cbd1c22e' ] ||
  { echo 'STATIC_HTML_CHANGED_ABORT'; exit 1; }
[ "$(hash /var/www/abutron-v7/client/assets/index-mc9QIao7.js)" = '343a4e648de81973fd7c<num>d0e6aed54f17259ca05d56003251176b212b9' ] ||
  { echo 'STATIC_JS_CHANGED_ABORT'; exit 1; }
[ "$(hash /var/www/abutron-v7/client/assets/index-Bi3X6S-L.css)" = '178290cbd554676db77e40e2e16a8feafc053553366ff678e088e4f8798c1749' ] ||
  { echo 'STATIC_CSS_CHANGED_ABORT'; exit 1; }

for svc in caddy.service postgresql.service redis-server.service abutron-v7-api.service abutron-v7-backup.timer; do
  systemctl is-active --quiet "$svc" || { echo "REQUIRED_SERVICE_NOT_ACTIVE $svc"; exit 1; }
done
systemctl is-enabled --quiet abutron-v7-backup.timer ||
  { echo 'BACKUP_TIMER_NOT_ENABLED_ABORT'; exit 1; }
[ "$(systemctl show abutron-v7-backup.service -p Result --value)" = 'success' ] ||
  { echo 'BACKUP_SERVICE_LAST_RUN_NOT_SUCCESS_ABORT'; exit 1; }
[ -f /etc/abutron/v7-backup-passphrase ] &&
[ "$(stat -c '%a %U:%G' /etc/abutron/v7-backup-passphrase)" = '600 root:root' ] ||
  { echo 'ENCRYPTED_BACKUP_KEY_NOT_PROTECTED_ABORT'; exit 1; }

http() {
  local result
  result="$(curl --silent --show-error --connect-timeout 3 --max-time 10 \
     --output /dev/null --write-out '%{http_code}' "$@")" ||
      { echo 'HTTPS_HEALTH_TRANSPORT_FAILED'; exit 1; }
  printf '%s' "$result"
}
must_http() {
  local expected="$1"
  shift
  local actual
  actual="$(http "$@")"
  [ "$actual" = "$expected" ] ||
   { echo "HTTP_HEALTH_MISMATCH EXPECTED=$expected ACTUAL=$actual"; exit 1; }
}

must_http 503 https://api.abutronfx.online/
must_http 200 https://abutronfx.online/
must_http 200 http://127.0.0.1:18110/health/ready
must_http 401 http://127.0.0.1:18110/api/v1/me
must_http 423 -X POST http://127.0.0.1:18110/api/v1/internal/billing/payment-confirmed
must_http 423 -X PUT http://127.0.0.1:18110/api/v1/devices

# Native peer-auth PG16 release store was freshly verified EMPTY (12 tables,
# PUBLIC CONNECT revoked, explicit app role retained) in the same root session.
native_audit="$(/usr/bin/python3 "$DB_AUDIT")" ||
    { echo 'NATIVE_CLEAN_DATABASE_AUDIT_FAILED_ABORT'; exit 1; }
printf '%s\n' "$native_audit" | grep -q 'V7_NATIVE_PG16_RELEASE_BASELINE_READONLY_PASS' ||
    { echo 'EMPTY_RELEASE_DB_NOT_VERIFIED_ABORT'; exit 1; }

install -o root -g root -m 0600 "$LIVE" "$OLD_BACKUP"
[ "$(hash "$OLD_BACKUP")" = "$EXPECTED_LIVE_SHA" ] ||
    { echo 'MAINTENANCE_ROLLBACK_BACKUP_CORRUPTED'; exit 1; }
TEMP="$(mktemp /etc/caddy/.Caddyfile-v7-freshstart-XXXXXXXX)"
install -o root -g root -m 0644 "$SOURCE" "$TEMP"
[ "$(hash "$TEMP")" = "$EXPECTED_SOURCE_SHA" ] ||
    { echo 'REVIEWED_RELEASE_CADDY_HASH_MISMATCH'; exit 1; }
/usr/bin/caddy validate --config "$TEMP" --adapter caddyfile >/dev/null ||
    { echo 'REVIEWED_RELEASE_CADDY_INVALID'; exit 1; }

# Changing exactly the Caddy routing configuration is this release's
# explicitly authorized action. Root-owned original remains protected.
ARMED=1
mv -f "$TEMP" "$LIVE"
TEMP=''
CODE_CHANGED=1
/usr/bin/caddy reload --config "$LIVE" --adapter caddyfile >/dev/null ||
    { echo 'CADDY_RELOAD_FAILED'; exit 1; }

# Wait for HTTPS apex to serve the ACTUAL shipped customer HTML, not maintenance.
visible=0
for i in $(seq 1 25); do
  if curl -sS --connect-timeout 2 --max-time 6 https://abutronfx.online/ |
       grep -q '<title>Abutron V7 Client Portal</title>'; then
    visible=1
    break
  fi
  sleep 1
done
[ "$visible" = 1 ] || { echo 'PUBLIC_CUSTOMER_HTML_NOT_LIVE'; exit 1; }

# Both real TLS virtual hosts must return the correct versioned JS/CSS.
must_http 200 https://www.abutronfx.online/
must_http 200 https://abutronfx.online/assets/index-mc9QIao7.js
must_http 200 https://abutronfx.online/assets/index-Bi3X6S-L.css
must_http 401 https://abutronfx.online/api/v1/me
must_http 401 https://abutronfx.online/api/v1/mobile/bootstrap
must_http 423 https://abutronfx.online/api/v1/admin/dashboard
must_http 423 -X POST https://abutronfx.online/api/v1/billing/subscriptions
must_http 423 -X POST https://abutronfx.online/api/v1/internal/billing/payment-confirmed
must_http 423 -X PUT https://abutronfx.online/api/v1/devices
must_http 503 https://api.abutronfx.online/
must_http 503 https://api.abutronfx.online/api/v1/me

# Invalid request proves HTTPS signup endpoint is routed and validators
# still reject. It cannot create a new account or send mail.
bad="$(http -X POST -H 'Content-Type: application/json' --data '{}' \
  https://abutronfx.online/api/v1/auth/register)"
case "$bad" in 422|429) ;; *) echo "INVALID_SIGNUP_CANARY_UNEXPECTED_HTTP=$bad"; exit 1;; esac

# Defend against direct spoofed-origin requests through HTTPS router.
bad_origin="$(curl --silent --show-error --connect-timeout 3 --max-time 8 \
    -o /dev/null -w '%{http_code}' -X OPTIONS \
    -H 'Origin: https://evil-abutronfx.online' \
    -H 'Access-Control-Request-Method: POST' \
    https://abutronfx.online/api/v1/auth/register)" ||
    { echo 'ORIGIN_PROBE_TRANSPORT_FAIL'; exit 1; }
case "$bad_origin" in 400|423) ;; *)
  echo "ORIGIN_PROBE_UNEXPECTED_HTTP=$bad_origin"; exit 1;; esac

[ "$(hash "$LIVE")" = "$EXPECTED_SOURCE_SHA" ] ||
    { echo 'RELEASE_CADDY_CHANGED_DURING_CHECK'; exit 1; }
[ "$(hash /opt/abutron/v7/backend/app/main.py)" = "$EXPECTED_MAIN_SHA" ] ||
    { echo 'NATIVE_V7_SECURITY_CODE_CHANGED_DURING_CHECK'; exit 1; }
PASSED=1
echo 'ABUTRON_V7_FRESH_START_READONLY_CUSTOMER_PORTAL_LIVE'
echo 'PUBLIC_HTTPS_CUSTOMER_HTML_AND_JS_200; LOGIN_401_UNAUTH; AUTH_ROUTES_ENABLED'
echo 'ADMIN_423; FINANCE_423; DEVICES_423; PUBLIC_API_SUBDOMAIN_503'
echo 'FRESH_CUSTOMER_SIGNUPS_EMAIL_VERIFICATION_ROUTED; NO_LIVE_ORDER_OR_PAYMENT'
echo 'MAINTENANCE_ROLLBACK_BACKUP_PRESERVED_ROOT_ONLY'
echo 'INDEPENDENT_BROWSER_MAIL_AND_OFFHOST_BACKUP_VALIDATION_STILL_NEEDED'
