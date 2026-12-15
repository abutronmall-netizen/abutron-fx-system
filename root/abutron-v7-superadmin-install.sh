#!/usr/bin/env bash
# V7 SUPERADMIN support only. NOT a customer promotion.
# Explicit root console required. Existing ADMIN stays functional.
set -Eeuo pipefail
umask 077
ROOT=/home/dcagent/abutron-recovery
LIVE_DIR=/opt/abutron/v7/backend/app
STAGE=$ROOT/staging/frontend-builds/backend-v7-rebuild/app
DIST=$ROOT/staging/frontend-builds/admin-v7-rebuild/dist
ADMIN=/var/www/abutron-v7/admin
BACKUP=/root/abutron-v7-pre-superadmin-20261022
MAIN=59bb4ba67fad43b832f18b060ef9a0631f33bcd036cfdfdbf1e9fe5f986f7169
CADDY=5ce495d0c20f03994c65d43555d7c97ec<num>f465182ebe8d9d9d5aeb2e42
MODEL_OLD=9cae7714573351ee7bcccc8fd3c842e94e4d64eadde<num>dd4baeb579e6c
MODEL_NEW=1e202bf257aed07374923127eae35a0b3202f87c6c81875ce5b55551ce45eca1
SEC_OLD=8019b3cb<num>a5778b2577fdad476e879822a<num>fcea9d7bb9e0d754
SEC_NEW=fd226daff<num>ef161d9709cb165f60a31a56fe9952c14e487a9f26d7ccd8
HTML_OLD=1d24753ba<num>a5facff308700ce4a57505ec2582543032ca7fd69d3aed9
HTML_NEW=f6f2bc57b145f899a407bd7e026263b39e32df10a552a8957e5ac06dcddac74c
JS_NEW=dcd92aba30b626cac7996d0b8d1280d0c84e884d12e7398ff009d2065da59102
ARMED=0
DONE=0
sha() { sha256sum "$1" | cut -d' ' -f1; }
pg() {
  /usr/sbin/runuser -u postgres -- /usr/bin/psql -X -q -A -t -v ON_ERROR_STOP=1 -d abutron_v7_release_store
}
code() {
  curl --silent --show-error --connect-timeout 2 --max-time 8 -o /dev/null -w '%{http_code}' "$@"
}
failure() {
  ret=$?
  trap - EXIT
  if [ "$ARMED" = 1 ] && [ "$DONE" = 0 ]; then
    echo 'SUPPORT_DEPLOY_FAILED_RESTORING_PREVIOUS_BACKEND_AND_ADMIN_INDEX'
    if [ -f "$BACKUP/models.py" ] &&
       [ "$(sha "$BACKUP/models.py")" = "$MODEL_OLD" ] &&
       [ "$(sha "$BACKUP/security.py")" = "$SEC_OLD" ]; then
      install -o root -g root -m 0644 "$BACKUP/models.py" "$LIVE_DIR/models.py" || :
      install -o root -g root -m 0644 "$BACKUP/security.py" "$LIVE_DIR/security.py" || :
      systemctl restart abutron-v7-api.service || :
    fi
    if [ -f "$BACKUP/admin-index.html" ] &&
       [ "$(sha "$BACKUP/admin-index.html")" = "$HTML_OLD" ]; then
      install -o root -g root -m 0644 "$BACKUP/admin-index.html" "$ADMIN/index.html" || :
    fi
  fi
  exit "$ret"
}
trap failure EXIT
trap 'exit 130' INT TERM

[ "$(id -u)" -eq 0 ] || { echo 'ROOT_BITVISE_REQUIRED'; exit 1; }
exec 9>/run/lock/abutron-v7-superadmin-support.lock
flock -n 9 || { echo 'ALREADY_RUNNING'; exit 1; }
[ ! -e "$BACKUP" ] || { echo 'PREVIOUS_ROOT_BACKUP_EXISTS'; exit 1; }
[ "$(sha /etc/caddy/Caddyfile)" = "$CADDY" ] || { echo 'LIVE_CADDY_CHANGED'; exit 1; }
[ "$(sha "$LIVE_DIR/main.py")" = "$MAIN" ]
[ "$(sha "$LIVE_DIR/models.py")" = "$MODEL_OLD" ] || { echo 'LIVE_MODEL_CHANGED'; exit 1; }
[ "$(sha "$LIVE_DIR/security.py")" = "$SEC_OLD" ] || { echo 'LIVE_SECURITY_CHANGED'; exit 1; }
[ "$(sha "$STAGE/models.py")" = "$MODEL_NEW" ] || { echo 'NEW_MODEL_CHANGED'; exit 1; }
[ "$(sha "$STAGE/security.py")" = "$SEC_NEW" ] || { echo 'NEW_SECURITY_CHANGED'; exit 1; }
[ "$(sha "$ADMIN/index.html")" = "$HTML_OLD" ] || { echo 'LIVE_ADMIN_HTML_CHANGED'; exit 1; }
[ "$(sha "$DIST/index.html")" = "$HTML_NEW" ] || { echo 'NEW_ADMIN_HTML_CHANGED'; exit 1; }
[ "$(sha "$DIST/assets/index-CcDR4lA0.js")" = "$JS_NEW" ] || { echo 'NEW_JS_CHANGED'; exit 1; }
for unit in caddy.service postgresql.service redis-server.service abutron-v7-api.service abutron-v7-backup.timer; do
  systemctl is-active --quiet "$unit" || { echo "INACTIVE_SERVICE=$unit"; exit 1; }
done
[ "$(code https://abutronfx.online/admin/)" = 200 ]
[ "$(code https://abutronfx.online/api/v1/admin/dashboard)" = 401 ]
[ "$(code -X POST https://abutronfx.online/api/v1/admin/brokers)" = 423 ]
[ "$(code https://api.abutronfx.online/)" = 503 ]

# The original SQLAlchemy Role enum has VARCHAR(8); adding SUPERADMIN
# requires a backwards-compatible ALTER to VARCHAR(16).
before="$(pg <<'SQL'
BEGIN READ ONLY;
SELECT data_type || ':' || character_maximum_length
FROM information_schema.columns WHERE table_schema='public' AND table_name='customers' AND column_name='role';
SELECT count(*) FROM public.customers WHERE role='SUPERADMIN';
ROLLBACK;
SQL
)"
[ "$before" = $'character varying:8\n0' ] ||
  { echo 'ROLE_COLUMN_NOT_VARCHAR8_OR_SUPERADMIN_EXISTS'; exit 1; }
install -d -o root -g root -m 0700 "$BACKUP"
install -o root -g root -m 0600 "$LIVE_DIR/models.py" "$BACKUP/models.py"
install -o root -g root -m 0600 "$LIVE_DIR/security.py" "$BACKUP/security.py"
install -o root -g root -m 0600 "$ADMIN/index.html" "$BACKUP/admin-index.html"
[ "$(sha "$BACKUP/models.py")" = "$MODEL_OLD" ]
[ "$(sha "$BACKUP/security.py")" = "$SEC_OLD" ]
[ "$(sha "$BACKUP/admin-index.html")" = "$HTML_OLD" ]
pg <<'SQL'
BEGIN;
SET LOCAL statement_timeout='15s';
SET LOCAL lock_timeout='3s';
DO $check$
DECLARE length_now int;
BEGIN
  SELECT character_maximum_length INTO length_now FROM information_schema.columns
  WHERE table_schema='public' AND table_name='customers' AND column_name='role';
  IF length_now<>8 THEN RAISE EXCEPTION 'BAD_ROLE_COLUMN_LENGTH'; END IF;
  IF EXISTS(SELECT 1 FROM public.customers WHERE role='SUPERADMIN') THEN
    RAISE EXCEPTION 'SUPERADMIN_ALREADY_ASSIGNED';
  END IF;
END;
$check$;
ALTER TABLE public.customers ALTER COLUMN role TYPE VARCHAR(16);
COMMIT;
SQL

ARMED=1
install -o root -g root -m 0644 "$STAGE/models.py" "$LIVE_DIR/models.py"
install -o root -g root -m 0644 "$STAGE/security.py" "$LIVE_DIR/security.py"
install -o root -g root -m 0644 "$DIST/assets/index-CcDR4lA0.js" "$ADMIN/assets/index-CcDR4lA0.js"
install -o root -g root -m 0644 "$DIST/index.html" "$ADMIN/index.html"
systemctl restart abutron-v7-api.service
ready=0
for i in $(seq 1 25); do
  if [ "$(curl -s --connect-timeout 2 --max-time 3 -o /dev/null -w '%{http_code}' http://127.0.0.1:18110/health/ready || :)" = 200 ]; then ready=1; break; fi
  sleep 1
done
[ "$ready" = 1 ] || { echo 'PRIVATE_API_NOT_READY'; exit 1; }
[ "$(sha "$LIVE_DIR/models.py")" = "$MODEL_NEW" ]
[ "$(sha "$LIVE_DIR/security.py")" = "$SEC_NEW" ]
[ "$(sha "$ADMIN/index.html")" = "$HTML_NEW" ]
[ "$(code https://abutronfx.online/admin/assets/index-CcDR4lA0.js)" = 200 ]
[ "$(code https://abutronfx.online/api/v1/admin/dashboard)" = 401 ]
[ "$(code -X POST https://abutronfx.online/api/v1/admin/brokers)" = 423 ]
[ "$(code -X POST https://abutronfx.online/api/v1/billing/subscriptions)" = 423 ]
[ "$(code https://api.abutronfx.online/)" = 503 ]
[ "$(sha /etc/caddy/Caddyfile)" = "$CADDY" ]
DONE=1
echo 'V7_SUPERADMIN_SUPPORT_NATIVE_INSTALLED_PASS'
echo 'PUBLIC_ADMIN_FRONTEND_ACCEPTS_SUPERADMIN; EXISTING_ADMIN_STILL_ALLOWED'
echo 'ROLE_COLUMN_WIDENED; NO_CUSTOMER_PROMOTED'
echo 'API_READ_ONLY_GUARDS_PRESERVED; CADDY_UNCHANGED'
echo 'RUN_SEPARATE_VERIFIED_ROOT_PROMOTION_FOR_ABUTRONCLOUD_GMAIL'
