set -e
TS=$(date -u +%Y%m%dT%H%M%SZ)
B=/root/backups/ros-portal-fix-$TS
mkdir -p $B
cp -p /usr/local/sbin/apex-ros-activity-feed.py $B/
cp -p /var/lib/apex/operator-live/ros-activity.json $B/
cat > $B/MANIFEST <<M
Backup before Research OS portal fix ($TS UTC).
Problem: /apex/ Portfolio page showed OPEN 0 and "No open positions reported" for IC9310 and IC9839,
while the broker export shows 1 open XAUUSD SELL on 9310 and 2 on 9839 (floating P&L was non-zero).
Cause: apex-ros-activity-feed.py took open_count from the IC runner status.json, whose open_positions
excludes positions of ABUTRON_IC_IGNORE_MAGICS, and hard-coded open_trades to [].
Change: display-only. IC open positions are read from the client trade-history export
(/var/lib/apex-signup/client-trade-history/<connection>.json, matched by connection_id_suffix),
falling back to the runner status when that export is missing, stale or older than 10 min.
Files: /usr/local/sbin/apex-ros-activity-feed.py, /var/lib/apex/operator-live/ros-activity.json (regenerated each minute)
M
( cd $B && sha256sum apex-ros-activity-feed.py ros-activity.json > SHA256SUMS )
cat > $B/REVERT.sh <<R
#!/bin/bash
set -e
cp -p $B/apex-ros-activity-feed.py /usr/local/sbin/apex-ros-activity-feed.py
systemctl start apex-ros-activity-feed.service
echo reverted
R
chmod +x $B/REVERT.sh
echo $B
cat $B/SHA256SUMS
