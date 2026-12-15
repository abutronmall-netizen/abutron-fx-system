#!/usr/bin/env bash
# Root-only encrypted LOCAL PostgreSQL V7 backup/timer installer.
# Does not change Caddy, emails, brokers, or external networks.
set -Eeuo pipefail
umask 077
test "$(id -u)" -eq 0 || { echo 'ROOT_REQUIRED'; exit 1; }
systemctl is-active --quiet postgresql
test -x /usr/bin/gpg && test -x /usr/bin/pg_dump
test "$(stat -c '%a %U:%G' /etc/abutron)" = '700 root:root'
test ! -e /etc/abutron/v7-backup-passphrase
test ! -e /etc/systemd/system/abutron-v7-backup.service
test ! -e /etc/systemd/system/abutron-v7-backup.timer
test ! -e /usr/local/sbin/abutron-v7-backup
printf '%s  %s\n' \
  '<num>c11e517aaadde<num>ee01b9ae01f5f7889c9a7383aaa7d6a16cb1' \
  /home/dcagent/abutron-recovery/infra/v7-release/abutron-v7-backup-runner_20261021.sh | sha256sum -c -
install -d -o root -g root -m 0700 /var/backups/abutron-v7
install -o root -g root -m 0700 /home/dcagent/abutron-recovery/infra/v7-release/abutron-v7-backup-runner_20261021.sh /usr/local/sbin/abutron-v7-backup
python3 - <<'PY'
import os,secrets
p="/etc/abutron/v7-backup-passphrase"
fd=os.open(p,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
with os.fdopen(fd,"w") as f: f.write(secrets.token_urlsafe(54)+"\n")
os.chown(p,0,0)
os.chmod(p,0o600)
PY
/usr/local/sbin/abutron-v7-backup
# Restore test uses a different temporary database, never the live one.
PROBE=abutron_v7_local_restore_probe_20261021
if runuser -u postgres -- psql -d postgres -Atqc \
    "SELECT 1 FROM pg_database WHERE datname='$PROBE'" | grep -qx 1; then
    echo 'EXISTING_RESTORE_PROBE_REFUSE'; exit 1
fi
mapfile -t BACKUPS < <(find /var/backups/abutron-v7 -maxdepth 1 \
    -type f -name 'abutron-v7-*.pgdump.gpg' -print)
test "${#BACKUPS[@]}" -eq 1 || { echo 'AMBIGUOUS_INITIAL_BACKUP'; exit 1; }
runuser -u postgres -- createdb --template=template0 "$PROBE"
trap 'runuser -u postgres -- dropdb --if-exists "$PROBE" >/dev/null 2>&1 || :' EXIT
gpg --batch --quiet --no-tty \
    --homedir /var/backups/abutron-v7/.gnupg --pinentry-mode loopback \
    --passphrase-file /etc/abutron/v7-backup-passphrase \
    --decrypt "${BACKUPS[0]}" \
    | runuser -u postgres -- /usr/bin/pg_restore --exit-on-error \
      --no-owner --no-acl --dbname="$PROBE"
TABLES="$(runuser -u postgres -- psql -d "$PROBE" -Atqc \
  "SELECT count(*) FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE'")"
CUSTOMERS="$(runuser -u postgres -- psql -d "$PROBE" -Atqc \
  'SELECT count(*) FROM public.customers')"
test "$TABLES" = 12 && test "$CUSTOMERS" = 0 || {
  echo 'RESTORED_BASELINE_SCHEMA_NOT_EXPECTED'; exit 1;
}
runuser -u postgres -- dropdb "$PROBE"
trap - EXIT
echo 'ENCRYPTED_LOCAL_BACKUP_RESTORE_TEST_PASS; INDEPENDENT_HOST_RESTORE_NOT_TESTED'
cat > /etc/systemd/system/abutron-v7-backup.service <<'UNIT'
[Unit]
Description=Abutron V7 encrypted local PostgreSQL backup (no external upload)
After=postgresql.service
Requires=postgresql.service

[Service]
Type=oneshot
User=root
Group=root
ExecStart=/usr/local/sbin/abutron-v7-backup
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ReadWritePaths=/var/backups/abutron-v7
ProtectHome=true
UNIT
cat > /etc/systemd/system/abutron-v7-backup.timer <<'TIMER'
[Unit]
Description=Abutron V7 daily encrypted local PostgreSQL backup

[Timer]
OnCalendar=*-*-* 03:10:00 UTC
RandomizedDelaySec=20min
Persistent=true
Unit=abutron-v7-backup.service

[Install]
WantedBy=timers.target
TIMER
chmod 0644 /etc/systemd/system/abutron-v7-backup.service /etc/systemd/system/abutron-v7-backup.timer
systemd-analyze verify /etc/systemd/system/abutron-v7-backup.service /etc/systemd/system/abutron-v7-backup.timer
systemctl daemon-reload
systemctl enable --now abutron-v7-backup.timer >/dev/null
echo 'V7_ENCRYPTED_LOCAL_BACKUP_TIMER_ENABLED; OFFSITE_NOT_COMPLETE'
