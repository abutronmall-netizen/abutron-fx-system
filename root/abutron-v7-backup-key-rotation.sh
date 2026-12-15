#!/usr/bin/env bash
# V7 NATIVE BACKUP KEY ROTATION, requires authorized Bitvise ROOT.
# No decryption key content printed, no public routing or trading changes.
# A previous root-only key copy is PRESERVED until new off-site ciphertext
# and independent recovery validation succeed.
set -Eeuo pipefail
umask 077

KEY=/etc/abutron/v7-backup-passphrase
DIR=/var/backups/abutron-v7
OLD=/etc/abutron/v7-backup-passphrase.previous-20261021
TIMER=abutron-v7-backup.timer
SERVICE=abutron-v7-backup.service
SUCCESS=0
ROTATED=0

cleanup() {
    code=$?
    if [ "$SUCCESS" != 1 ]; then
        if [ "$ROTATED" = 1 ]; then
            if [ -f "$KEY" ] && [ -f "$OLD" ]; then
                mv "$KEY" /etc/abutron/v7-backup-passphrase.unverified-20261021
                chmod 0600 /etc/abutron/v7-backup-passphrase.unverified-20261021
                cp -a "$OLD" "$KEY"
            fi
        fi
        echo "V7_BACKUP_KEY_ROTATION_INCOMPLETE (exit $code); old root key retained" >&2
    fi
    systemctl start "$TIMER" >/dev/null 2>&1 || :
}
trap cleanup EXIT

[ "$(id -u)" -eq 0 ] || { echo "DIRECT_ROOT_BITVISE_REQUIRED"; exit 1; }
[ "$(stat -c '%a %U:%G' /etc/abutron)" = "700 root:root" ]
[ "$(stat -c '%a %U:%G' "$DIR")" = "700 root:root" ]
[ "$(stat -c '%a %U:%G' "$KEY")" = "600 root:root" ]
[ ! -e "$OLD" ] || { echo "PREVIOUS_KEY_EXISTS_REVIEW_REQUIRED"; exit 1; }
[ ! -e /etc/abutron/v7-backup-passphrase.unverified-20261021 ]
systemctl is-active --quiet postgresql
systemctl is-active --quiet "$TIMER"
[ -x /usr/local/sbin/abutron-v7-backup ]
[ "$(stat -c '%a %U:%G' /usr/local/sbin/abutron-v7-backup)" = "700 root:root" ]
[ "$(df --output=avail -k "$DIR" | tail -1)" -gt <num> ]

# Encrypted backup archives exist before rotation; never remove those.
shopt -s nullglob
before=("$DIR"/abutron-v7-*.pgdump.gpg)
[ "${#before[@]}" -ge 1 ] || { echo "NO_PREVIOUS_BACKUP"; exit 1; }
for archive in "${before[@]}"; do
    [ -f "$archive" ] && [ -f "$archive.sha256" ]
done

systemctl stop "$TIMER"
# Preserve the old credential as root-only locally, so earlier backups
# remain recoverable until their replacement is independently verified.
cp -a "$KEY" "$OLD"
chmod 0600 "$OLD"
chown root:root "$OLD"

# Generate a fresh key LOCALLY; never echo, log, paste or upload it.
python3 - <<'PY'
import os,secrets
p="/etc/abutron/v7-backup-passphrase.new-20261021"
fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
with os.fdopen(fd,"w") as f:
    f.write(secrets.token_urlsafe(60)+"\n")
os.chmod(p,0o600)
os.chown(p,0,0)
PY
mv /etc/abutron/v7-backup-passphrase.new-20261021 "$KEY"
ROTATED=1
[ "$(stat -c '%a %U:%G' "$KEY")" = "600 root:root" ]
# Actual existing systemd backup service is the only backup writer.
systemctl start "$SERVICE"
[ "$(systemctl show "$SERVICE" -p Result --value)" = success ]
[ "$(systemctl show "$SERVICE" -p ExecMainStatus --value)" = 0 ]

# Find fresh ciphertext by excluding all existing prior basenames.
fresh=""
for file in "$DIR"/abutron-v7-*.pgdump.gpg; do
    seen=0
    for prior in "${before[@]}"; do
        if [ "$file" = "$prior" ]; then seen=1; break; fi
    done
    if [ "$seen" = 0 ]; then
        [ -z "$fresh" ] || { echo "MULTIPLE_NEW_BACKUPS_REVIEW_REQUIRED"; exit 1; }
        fresh="$file"
    fi
done
[ -n "$fresh" ] || { echo "ROTATED_ARCHIVE_MISSING"; exit 1; }
[ -f "$fresh.sha256" ]
sha256sum -c "$fresh.sha256" >/dev/null

# Verify new key decrypts a well-formed PG custom archive without
# writing plaintext to the filesystem.
gpg --batch --quiet --no-tty \
    --homedir "$DIR/.gnupg" --pinentry-mode loopback \
    --passphrase-file "$KEY" --decrypt "$fresh" \
    | /usr/bin/pg_restore --list >/dev/null

SUCCESS=1
echo "V7_BACKUP_KEY_ROTATED_AND_NEW_LOCAL_ENCRYPTED_BACKUP_VERIFIED"
echo "OLD_KEY_PRESERVED_ROOT_ONLY_FOR_HISTORICAL_RECOVERY"
echo "OFFSITE_NEW_CIPHERTEXT_AND_SEPARATE_NEW_KEY_VAULT_STILL_REQUIRED"
