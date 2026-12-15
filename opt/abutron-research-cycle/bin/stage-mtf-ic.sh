#!/bin/bash
# ros-mtf (David t591u 10 Dec 2026): stage the read-only IC Markets DEMO feed (ABUTRON_IC_QUOTES_V1/BARS_V1) for the
# unprivileged MTF plan writer. Runs as root (ExecStartPre=+). READ-ONLY on the source; header lines 3-5 (account
# identity) blanked; only ICMarketsSC-Demo / DEMO exports accepted. Same rules as /opt/abutron-research-os/bin/stage-feed.sh.
set -eo pipefail
BASE="$RC_MTF_STAGE_DIR"; [ -n "$BASE" ] || BASE=/run/abutron-rc-mtf
DST="$BASE/ic"
install -d -m 0750 -o researchos -g researchos "$DST"
for pat in ABUTRON_IC_QUOTES_V1 ABUTRON_IC_BARS_V1; do
  f=$(ls -t /var/lib/private/abutron-client-mt5-*/terminal/MQL5/Files/$pat.txt 2>/dev/null | head -1 || true)
  [ -n "$f" ] || { echo "IC: $pat missing"; continue; }
  envline=$(sed -n 6p "$f" | tr -d '\0\r'); srvline=$(sed -n 4p "$f" | tr -d '\0\r')
  if [ "$envline" != "DEMO" ] || [ "$srvline" != "ICMarketsSC-Demo" ]; then echo "IC: skip $pat (not an IC DEMO export)"; continue; fi
  out="$DST/$(basename "$f")"
  tr -d '\0' < "$f" | awk 'NR>=3 && NR<=5 {print "-"; next} {print}' > "$out.tmp"
  touch -r "$f" "$out.tmp"; chown researchos:researchos "$out.tmp"; chmod 0640 "$out.tmp"; mv -f "$out.tmp" "$out"
done
exit 0
