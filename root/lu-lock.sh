#!/bin/bash
# usage: lu-lock.sh <unit-state-dir-name>   (e.g. abutron-client-mt5-<cid>)
set -e
B=$(cat /root/.lu-backup); N=$1
for LU in /var/lib/private/$N/wine/drive_c/users/*/AppData/Roaming/MetaQuotes/Terminal/*/liveupdate; do
 [ -d "$LU" ] || continue
 if lsattr -d "$LU" | grep -q -- '-i-'; then echo "already locked: $N"; continue; fi
 H=$(basename $(dirname $LU)); mkdir -p $B/$N/$H
 echo "$(stat -c '%a %U' "$LU") $LU" >> $B/modes.txt
 cp -a "$LU"/. $B/$N/$H/
 find "$LU" -mindepth 1 -delete
 chmod 0500 "$LU"; chattr +i "$LU"
 echo "locked $N/$H $(stat -c '%a' "$LU") $(lsattr -d "$LU" | cut -c1-22)"
done
