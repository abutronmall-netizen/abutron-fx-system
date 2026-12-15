#!/usr/bin/env bash
# REVIEW-REQUIRED privileged handoff, 2026-10-21.
# Installs ONLY a localhost V7 production-mode service on native PostgreSQL/Redis.
# Public Caddy remains maintenance-only. No public registration or broker orders.
set -Eeuo pipefail
umask 077
export DEBIAN_FRONTEND=noninteractive
created_service=0
finished=0
safe_exit() {
    local code=$?
    if [ "$finished" != 1 ]; then
        echo "V7 PRIVATE SETUP INCOMPLETE (exit $code). Public Caddy NOT changed." >&2
        if [ "$created_service" = 1 ]; then
            systemctl disable --now abutron-v7-api.service >/dev/null 2>&1 || :
            echo 'New private V7 API service disabled after failed verification.' >&2
        fi
    fi
}
trap safe_exit EXIT

HOST_ARCHIVE="/home/dcagent/abutron-recovery/releases/abutron-v7-readonly-candidate-20261021.tar.gz"
CONSTRAINTS="/home/dcagent/abutron-recovery/releases/v7-python-tested-constraints-20261021.txt"
SCHEMA_ARCHIVE="/home/dcagent/abutron-recovery/validation/abutron_v7_release_empty_baseline_20261021.dump"
RELEASE_HASH="<REDACTED>"
CONSTRAINT_HASH="<REDACTED>"
SCHEMA_HASH="<REDACTED>"
OS_USER="abutron_v7_release_app"
DB_NAME="abutron_v7_release_store"
INSTALL_DIR="/opt/abutron/v7"

printf 'ABUTRON V7 private native service preflight\n'
if [ "$(id -u)" -ne 0 ]; then echo 'Requires direct authorized root terminal'; exit 1; fi
if [ ! -r /etc/abutron/v7-email.env ]; then
    echo 'Root-owned Resend key file is missing'; exit 1
fi
if [ "$(stat -c '%a %U:%G' /etc/abutron/v7-email.env)" != '600 root:root' ]; then
    echo 'Resend file ownership/permissions are not correct'; exit 1
fi
if [ -e "$INSTALL_DIR" ] || [ -e /etc/systemd/system/abutron-v7-api.service ] ||
   [ -e /etc/abutron/v7-api.env ]; then
    echo 'An existing V7 native installation exists. Refuse to overwrite.'; exit 1
fi
for pair in "$RELEASE_HASH $HOST_ARCHIVE" "$CONSTRAINT_HASH $CONSTRAINTS" "$SCHEMA_HASH $SCHEMA_ARCHIVE"; do
    expected="${pair%% *}"
    filename="${pair#* }"
    if [ ! -f "$filename" ] || [ "$(sha256sum "$filename" | cut -d' ' -f1)" != "$expected" ]; then
        echo 'A required source package has the wrong checksum. No changes made.'; exit 1
    fi
done
if ! grep -q '^ABUTRON_RESEND_API_KEY=re_' /etc/abutron/v7-email.env; then
    echo 'Resend key header not found (actual key was not read/logged)'; exit 1
fi
if ! /usr/bin/caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null 2>&1; then
    echo 'Existing public maintenance gateway failed validation. Stop.'; exit 1
fi
echo 'Source SHA256 checks, Resend-file metadata and current Caddy preflight PASS.'

echo 'Installing native Ubuntu-managed PostgreSQL16, Redis7 and Python venv support.'
apt-get update -qq
apt-get install -y -qq postgresql-16 postgresql-client-16 redis-server python3.12-venv
systemctl enable --now postgresql redis-server >/dev/null
if ! pg_lsclusters -h | awk '$1=="16" && $2=="main" && $4=="online" {ok=1} END{exit !ok}'; then
    pg_ctlcluster 16 main start
fi
/usr/lib/postgresql/16/bin/pg_isready -h /var/run/postgresql -p 5432 -q
/usr/bin/redis-cli -h 127.0.0.1 -p 6379 ping | grep -qx PONG
bad_listeners="$(ss -H -lnt '( sport = :5432 or sport = :6379 )' \
    | awk '{print $4}' | grep -Fv '127.0.0.1:' \
    | grep -Fv '[::1]:' || true)"
if [ -n "$bad_listeners" ]; then
    echo 'Native DB/cache is not loopback-only. STOP.'; exit 1
fi

# Avoid putting the app user in a privileged group.
if id "$OS_USER" >/dev/null 2>&1; then
    echo 'Existing OS service user found; review account manually.'; exit 1
fi
useradd --system --no-create-home --shell /usr/sbin/nologin --user-group "$OS_USER"
if runuser -u postgres -- psql -d postgres -Atqc "SELECT 1 FROM pg_roles WHERE rolname='$OS_USER'" | grep -qx 1; then
    echo 'Existing native PostgreSQL role found; refuse to replace.'; exit 1
fi
if runuser -u postgres -- psql -d postgres -Atqc "SELECT 1 FROM pg_database WHERE datname='$DB_NAME'" | grep -qx 1; then
    echo 'Existing native PostgreSQL V7 database found; refuse to overwrite.'; exit 1
fi

# Fresh database in the native MANAGED postgres cluster, never copied customer data.
runuser -u postgres -- psql -d postgres -v ON_ERROR_STOP=1 -q     -c "CREATE ROLE $OS_USER LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;"
runuser -u postgres -- createdb --template=template0 --encoding=UTF8 "$DB_NAME"
install -o postgres -g postgres -m 0600 "$SCHEMA_ARCHIVE"     /var/lib/postgresql/v7-empty-schema-bootstrap-20261021.dump
runuser -u postgres -- /usr/lib/postgresql/16/bin/pg_restore     --exit-on-error --no-owner --no-acl --dbname="$DB_NAME"     /var/lib/postgresql/v7-empty-schema-bootstrap-20261021.dump
rm -f /var/lib/postgresql/v7-empty-schema-bootstrap-20261021.dump
runuser -u postgres -- psql -d "$DB_NAME" -v ON_ERROR_STOP=1 -q <<'SQL'
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT CONNECT ON DATABASE abutron_v7_release_store TO abutron_v7_release_app;
GRANT USAGE ON SCHEMA public TO abutron_v7_release_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO abutron_v7_release_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO abutron_v7_release_app;
SQL
app_rows="$(runuser -u "$OS_USER" -- /usr/bin/psql -h /var/run/postgresql     -U "$OS_USER" -d "$DB_NAME" -Atqc 'SELECT count(*) FROM public.customers')"
[ "$app_rows" = "0" ] || { echo 'Refusing a nonempty new production customer DB'; exit 1; }
table_count="$(runuser -u "$OS_USER" -- /usr/bin/psql -h /var/run/postgresql     -U "$OS_USER" -d "$DB_NAME" -Atqc     "SELECT count(*) FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE'")"
[ "$table_count" = "12" ] || { echo 'Native PostgreSQL schema table count wrong'; exit 1; }
echo 'Isolated native production database: 12 empty tables; peer-auth non-superuser verified.'

install -d -o root -g root -m 0755 /opt/abutron "$INSTALL_DIR"
tar -xzf "$HOST_ARCHIVE" -C "$INSTALL_DIR" --no-same-owner --no-same-permissions
chown -R root:root "$INSTALL_DIR"
find "$INSTALL_DIR" -type d -exec chmod 0755 {} +
find "$INSTALL_DIR" -type f -exec chmod 0644 {} +
/usr/bin/python3 -m venv "$INSTALL_DIR/venv"
"$INSTALL_DIR/venv/bin/pip" install --disable-pip-version-check --no-cache-dir     -c "$CONSTRAINTS" "$INSTALL_DIR/backend" >/dev/null
# Deliberately avoid importing the app from this root shell. Its environment
# must be installed by the dedicated systemd service, not inherited here.
# Secrets are generated locally in the authorized root shell; never print values.
if [ ! -d /etc/abutron ] || [ "$(stat -c '%a %U:%G' /etc/abutron)" != '700 root:root' ]; then
    echo 'Root secrets directory permissions have changed'; exit 1
fi
"$INSTALL_DIR/venv/bin/python" - <<'PY'
import os, secrets
p="/etc/abutron/v7-api.env"
if os.path.exists(p):
    raise RuntimeError("Existing release secrets file; refusing overwrite")
items=[
"ABUTRON_ENV=production",
"ABUTRON_API_HOST=127.0.0.1",
"ABUTRON_API_PORT=18110",
"ABUTRON_DATABASE_URL=postgresql+asyncpg://abutron_v7_release_app@/abutron_v7_release_store?host=/var/run/postgresql&port=5432",
"ABUTRON_REDIS_URL=redis://127.0.0.1:6379/5",
"ABUTRON_CORS_ORIGINS=https://abutronfx.online,https://www.abutronfx.online",
"ABUTRON_AUTO_CREATE_SCHEMA=false",
"ABUTRON_KRONOS_PUSH_ENABLED=false",
"ABUTRON_PUSH_GATEWAY_ENABLED=false",
]
for name in ("ABUTRON_JWT_SECRET","ABUTRON_SERVICE_TOKEN","ABUTRON_BILLING_WEBHOOK_SECRET"):
    items.append(name+"="+secrets.token_urlsafe(48))
fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
with os.fdopen(fd,"w") as stream:
    stream.write("\n".join(items)+"\n")
os.chown(p,0,0)
os.chmod(p,0o600)
PY

cat > /etc/systemd/system/abutron-v7-api.service <<'UNIT'
[Unit]
Description=Abutron V7 Customer API - PRIVATE READ-ONLY RELEASE CANDIDATE
After=network-online.target postgresql.service redis-server.service
Wants=network-online.target
Requires=postgresql.service redis-server.service

[Service]
Type=simple
User=abutron_v7_release_app
Group=abutron_v7_release_app
WorkingDirectory=/opt/abutron/v7/backend
EnvironmentFile=/etc/abutron/v7-api.env
EnvironmentFile=/etc/abutron/v7-email.env
ExecStart=/opt/abutron/v7/venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 18110 --no-access-log --proxy-headers --forwarded-allow-ips 127.0.0.1
Restart=on-failure
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ProtectKernelTunables=true
ProtectKernelModules=true
ProtectControlGroups=true
RestrictSUIDSGID=true
LockPersonality=true
UMask=0077
LimitNOFILE=65536

[Install]
WantedBy=multi-user.target
UNIT
chown root:root /etc/systemd/system/abutron-v7-api.service
chmod 0644 /etc/systemd/system/abutron-v7-api.service
created_service=1
systemd-analyze verify /etc/systemd/system/abutron-v7-api.service
systemctl daemon-reload
systemctl enable --now abutron-v7-api.service >/dev/null
for attempt in $(seq 1 15); do
    if curl --silent --fail --connect-timeout 1 --max-time 2         http://127.0.0.1:18110/health/ready >/dev/null; then break; fi
    sleep 1
done
if ! curl --silent --fail --connect-timeout 2 --max-time 5     http://127.0.0.1:18110/health/ready >/dev/null; then
    echo 'Private backend not ready; disabling the new service (no public cutover).'
    systemctl disable --now abutron-v7-api.service >/dev/null || :
    exit 1
fi
# No synthetic data is routed via this service. Reject public publish here.
auth_status="$(curl -sS --connect-timeout 2 --max-time 4 -o /dev/null     -w '%{http_code}' http://127.0.0.1:18110/api/v1/me)"
[ "$auth_status" = '401' ] || { echo 'Unexpected private authentication access'; exit 1; }
finance_status="$(curl -sS --connect-timeout 2 --max-time 4 -o /dev/null     -w '%{http_code}' -X POST     http://127.0.0.1:18110/api/v1/internal/billing/payment-confirmed)"
[ "$finance_status" = '423' ] || { echo 'Unblocked financial mutation'; exit 1; }
public_status="$(curl --silent --show-error --connect-timeout 2 --max-time 5     -o /dev/null -w '%{http_code}' https://api.abutronfx.online/)"
[ "$public_status" = '503' ] || { echo 'PUBLIC API NO LONGER LOCKED. INVESTIGATE'; exit 1; }
echo 'V7_PRIVATE_NATIVE_SERVICE_READY: localhost18110 /health/ready=200 auth=401 finance=423 PUBLIC_API=503'
echo 'NO public customer release, no real email test, no DEMO/LIVE broker orders.'
finished=1
