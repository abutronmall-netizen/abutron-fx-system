#!/usr/bin/env bash
set -Eeuo pipefail
echo "ABUTRON_COLD_ARCHIVE_BATCH_START $(date -u -Is)"
for part in restore-usr restore-root restore-home restore-opt restore-var; do
  /usr/local/sbin/abutron-cold-archive-20261118.py --archive "$part"
done
/usr/local/sbin/abutron-cold-archive-restore-prune-20261118.py
echo "ABUTRON_COLD_ARCHIVE_BATCH_COMPLETE $(date -u -Is)"
