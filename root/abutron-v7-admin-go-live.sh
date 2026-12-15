#!/usr/bin/env bash
# Admin READ-ONLY access on the already-live V7 client origin /admin/.
# One-time root deployment from reviewed source. No broker, payment,
# license status, database account edits, TLS DNS or service restarts.
set -Eeuo pipefail
umask 077

BASE=/home/dcagent/abutron-recovery
SOURCE=$BASE/staging/frontend-builds/admin-v7-rebuild/dist
NEW_CADDY=$BASE/infra/v7-release/Caddyfile.v7-fresh-start-client-admin-readonly-20261022
OLD_SHA=05aa64def59fb5aa634ff41246adfe08b29f1d14e58b8f88fb1d13081cacfeb1
NEW_SHA=5ce495d0c20f03994c65d43555d7c97ec<num>f465182ebe8d9d9d5aeb2e42
LIVE=/etc/caddy/Caddyfile
BACKUP=/root/abutron-v7-client-only-before-admin-20261022.Caddyfile
STATIC=/var/www/abutron-v7/admin
HTML_HASH=1d24753ba<num>a5facff308700ce4a57505ec2582543032ca7fd69d3aed9
JS_HASH=09c6d97a2a7dbfbd7e07151f2eb88cad6f72d68efb<num>d35fa1cc8e334d8
CSS_HASH=e350b6d7bd390e9de1d55bf6232d4e716c431a1bb61d213b4b571c7febe62782
MAIN_HASH=59bb4ba67fad43b832f18b060ef9a0631f33bcd036cfdfdbf1e9fe5f986f7169
CONFIG_HASH=fff3a<num>a10a13ee989036314900fdae<num>eda8ca8421d17a6be62
TEMP=''
ROOT_STAGE=''
ROLLED=0
STAGED=0
PASSED=0

hash() { sha256sum "$1" | cut -d' ' -f1; }
fail() {
  local result=$?
  trap - EXIT INT TERM
  if [ -n "$TEMP" ]; then rm -f -- "$TEMP"; fi
  if [ "$ROLLED" = 1 ] && [ "$PASSED" = 0 ]; then
    echo "V7_ADMIN_RELEASE_FAILED_RESTORING_CUSTOMER_ONLY_CADDY"
    if [ -f "$BACKUP" ] && [ "$(hash "$BACKUP")" = "$OLD_SHA" ]; then
      emergency="$(mktemp /etc/caddy/.restore-v7-customer-only-XXXXXXXX)"
      if install -o root -g root -m 0644 "$BACKUP" "$emergency" &&
          mv -f "$emergency" "$LIVE" &&
          /usr/bin/caddy reload --config "$LIVE" --adapter caddyfile >/dev/null 2>&1; then
        echo "V7_CUSTOMER_ONLY_CADDY_ROLLBACK_PASS"
      else
        echo "V7_CUSTOMER_ONLY_CADDY_ROLLBACK_MANUAL_ACTION_REQUIRED"
      fi
    else
      echo "V7_CUSTOMER_ONLY_CADDY_BACKUP_MISSING_OR_CORRUPTED"
    fi
  fi
  if [ "$STAGED" = 1 ] && [ "$PASSED" = 0 ]; then
    rm -f -- "$STATIC/index.html" "$STATIC/assets/index-DCLLophd.js" "$STATIC/assets/index-4gOvb9GT.css"
    rmdir "$STATIC/assets" "$STATIC" 2>/dev/null || echo 'ADMIN_STATIC_CLEANUP_REQUIRES_REVIEW'
  fi
  exit "$result"
}
trap fail EXIT
trap 'exit 130' INT TERM

[ "$(id -u)" = 0 ] || { echo ROOT_BITVISE_REQUIRED; exit 1; }
exec 9>/run/lock/abutron-v7-readonly-admin-release.lock
flock -n 9 || { echo ADMIN_RELEASE_ALREADY_RUNNING_ABORT; exit 1; }
[ "$(hash "$LIVE")" = "$OLD_SHA" ] || { echo CUSTOMER_LIVE_CONFIG_CHANGED_ABORT; exit 1; }
[ "$(hash "$NEW_CADDY")" = "$NEW_SHA" ] || { echo ADMIN_RELEASE_CADDY_HASH_CHANGED_ABORT; exit 1; }
[ ! -e "$STATIC" ] && [ ! -L "$STATIC" ] || { echo ADMIN_STATIC_DIR_ALREADY_EXISTS_ABORT; exit 1; }
[ ! -e "$BACKUP" ] || { echo ADMIN_OLD_ROOT_BACKUP_ALREADY_EXISTS_ABORT; exit 1; }

[ "$(hash "$SOURCE/index.html")" = "$HTML_HASH" ] ||
  { echo ADMIN_HTML_BUNDLE_HASH_CHANGED_ABORT; exit 1; }
[ "$(hash "$SOURCE/assets/index-DCLLophd.js")" = "$JS_HASH" ] ||
  { echo ADMIN_JS_BUNDLE_HASH_CHANGED_ABORT; exit 1; }
[ "$(hash "$SOURCE/assets/index-4gOvb9GT.css")" = "$CSS_HASH" ] ||
  { echo ADMIN_CSS_BUNDLE_HASH_CHANGED_ABORT; exit 1; }
[ "$(hash /opt/abutron/v7/backend/app/main.py)" = "$MAIN_HASH" ] ||
  { echo NATIVE_MUTATION_GUARD_CHANGED_ABORT; exit 1; }
[ "$(hash /opt/abutron/v7/backend/app/config.py)" = "$CONFIG_HASH" ] ||
  { echo NATIVE_ORIGIN_GUARD_CHANGED_ABORT; exit 1; }
for unit in caddy.service postgresql.service redis-server.service abutron-v7-api.service abutron-v7-backup.timer; do
  systemctl is-active --quiet "$unit" ||
    { echo "REQUIRED_NATIVE_SERVICE_NOT_ACTIVE $unit"; exit 1; }
done

probe() {
  local expected="$1"
  shift
  actual="$(curl --silent --show-error --connect-timeout 3 --max-time 8 \
      --output /dev/null --write-out '%{http_code}' "$@")" ||
      { echo 'PUBLIC_PROBE_TRANSPORT_FAILED'; exit 1; }
  [ "$actual" = "$expected" ] ||
      { echo "HTTP_CHECK_FAILED_EXPECTED=${expected}_ACTUAL=${actual}"; exit 1; }
}
probe 200 https://abutronfx.online/
probe 401 https://abutronfx.online/api/v1/me
probe 423 https://abutronfx.online/api/v1/admin/dashboard
probe 503 https://api.abutronfx.online/

# Stage exact reviewed admin-only build, never link a world-writable path.
# Customer frontend is untouched.
install -d -o root -g root -m 0755 "$STATIC"
STAGED=1
install -d -o root -g root -m 0755 "$STATIC/assets"
install -o root -g root -m 0644 "$SOURCE/index.html" "$STATIC/index.html"
install -o root -g root -m 0644 "$SOURCE/assets/index-DCLLophd.js" "$STATIC/assets/index-DCLLophd.js"
install -o root -g root -m 0644 "$SOURCE/assets/index-4gOvb9GT.css" "$STATIC/assets/index-4gOvb9GT.css"
[ "$(hash "$STATIC/index.html")" = "$HTML_HASH" ]
[ "$(hash "$STATIC/assets/index-DCLLophd.js")" = "$JS_HASH" ]
[ "$(hash "$STATIC/assets/index-4gOvb9GT.css")" = "$CSS_HASH" ]
echo V7_ADMIN_PUBLIC_STATIC_STAGED_HASHES_VERIFIED

install -o root -g root -m 0600 "$LIVE" "$BACKUP"
[ "$(hash "$BACKUP")" = "$OLD_SHA" ] ||
    { echo CUSTOMER_CADDY_BACKUP_HASH_MISMATCH; exit 1; }
TEMP="$(mktemp /etc/caddy/.Caddyfile-v7-admin-XXXXXXXX)"
install -o root -g root -m 0644 "$NEW_CADDY" "$TEMP"
[ "$(hash "$TEMP")" = "$NEW_SHA" ]
/usr/bin/caddy validate --config "$TEMP" --adapter caddyfile >/dev/null ||
    { echo ADMIN_CADDY_SYNTAX_INVALID; exit 1; }
ROLLED=1
mv -f "$TEMP" "$LIVE"
TEMP=''
/usr/bin/caddy reload --config "$LIVE" --adapter caddyfile >/dev/null ||
    { echo ADMIN_CADDY_RELOAD_FAILED; exit 1; }

# Admin static HTML is public but protected data comes only from backend
# require_admin JWT. Customer credentials CANNOT fetch admin data.
probe 200 https://abutronfx.online/admin/
probe 200 https://abutronfx.online/admin/assets/index-DCLLophd.js
probe 200 https://abutronfx.online/admin/assets/index-4gOvb9GT.css
probe 401 https://abutronfx.online/api/v1/admin/dashboard
probe 401 https://abutronfx.online/api/v1/admin/customers
probe 401 https://abutronfx.online/api/v1/admin/licenses
probe 401 https://abutronfx.online/api/v1/admin/audit-events
probe 423 -X PUT https://abutronfx.online/api/v1/admin/licenses/<num>-0000-0000-0000-000000000001
probe 423 -X POST https://abutronfx.online/api/v1/admin/brokers
probe 423 -X POST https://abutronfx.online/api/v1/billing/subscriptions
probe 423 https://abutronfx.online/api/v1/admin/unknown
probe 401 https://abutronfx.online/api/v1/me
probe 200 https://abutronfx.online/assets/index-mc9QIao7.js
probe 503 https://api.abutronfx.online/
[ "$(hash "$LIVE")" = "$NEW_SHA" ] ||
    { echo INSTALLED_ADMIN_CADDY_HASH_CHANGED; exit 1; }
[ "$(hash /opt/abutron/v7/backend/app/main.py)" = "$MAIN_HASH" ] ||
    { echo NATIVE_MUTATION_GUARD_CHANGED; exit 1; }
PASSED=1
echo V7_READONLY_ADMIN_PANEL_PUBLICLY_ROUTED_PASS
echo PUBLIC_ADMIN_LOGIN_PAGE_200; ADMIN_DATA_REQUIRES_ADMIN_JWT_401
echo ADMIN_WRITES_423; CLIENT_PORTAL_UNCHANGED; API_SUBDOMAIN_503
echo ROOT_CUSTOMER_ONLY_CADDY_BACKUP_PRESERVED_FOR_ROLLBACK
echo ADMIN_SIGNIN_REQUIRES_SEPARATELY_VERIFIED_AND_APPROVED_ADMIN_ACCOUNT
