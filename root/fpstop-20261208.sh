#!/bin/bash
set -u
declare -A CID=([1636]=80cf848587fcec6311dd93560c1c46c6 [1622]=14eef404262094655b2040c8ced86a53 [2582]=6c396441ac5d4b76b2f1ffaf2951beb3)
TS=$(date -u +%Y%m%dT%H%M%SZ)
for a in 1636 1622 2582; do
  c=${CID[$a]}; B=/root/backups/fp$a-vip-$TS; mkdir -p $B/orig/systemd $B/orig/worker-dropins $B/orig/term; chmod 700 $B
  F=/var/lib/private/abutron-client-mt5-$c/terminal/MQL5/Files; ST=/var/lib/private/abutron-client-mt5-$c/terminal
  cp -a /etc/systemd/system/abutron-v9-production-fp-$a.service /etc/systemd/system/abutron-v9-production-fp-$a.timer $B/orig/systemd/ 2>/dev/null
  cp -a /etc/systemd/system/abutron-v9-production-fp-$a.service.d $B/orig/systemd/ 2>/dev/null
  cp -a /etc/systemd/system/abutron-client-mt5-$c.service.d/. $B/orig/worker-dropins/ 2>/dev/null
  systemctl cat abutron-client-mt5-$c.service > $B/orig/worker.transient.service 2>/dev/null
  systemctl show abutron-client-mt5-$c.service -p ExecStart > $B/orig/handoff-execstart.txt
  cp -a $ST/MQL5/Profiles/Charts/Default/chart01.chr $B/orig/term/ 2>/dev/null
  SR=$(ls $F/ABUTRON_FP_POSITION_STOP_RISK_V1_*.txt 2>/dev/null | head -1); [ -n "$SR" ] && cp -a "$SR" $B/orig/position-stop-risk.txt
  cp -a /var/lib/private/abutron-client-mt5-$c/worker-health.json $B/orig/ 2>/dev/null
  { for u in abutron-v9-production-fp-$a.timer abutron-v9-production-fp-$a.service abutron-client-mt5-$c.service; do echo "$u active=$(systemctl is-active $u) enabled=$(systemctl is-enabled $u 2>/dev/null)"; done; } > $B/orig/unit-states.txt
  cat > $B/REVERT.sh <<R
#!/bin/bash
# FP DEMO $a: restore V9 (re-enable + start the V9 production timer). The V9 bridge EA was never detached (terminal not restarted), so nothing else to restore.
# If a later step staged a VIP drop-in (96-fp$a-vip-*.conf) it is removed here; the terminal is NOT restarted by this script.
rm -f /etc/systemd/system/abutron-client-mt5-$c.service.d/96-fp$a-vip-*.conf
systemctl daemon-reload
systemctl enable --now abutron-v9-production-fp-$a.timer
systemctl is-active abutron-v9-production-fp-$a.timer
R
  chmod 700 $B/REVERT.sh
  cat > $B/MANIFEST <<M
fp$a-vip $TS (UTC). David 8 Dec 2026 20:24 SAST: stop V9 on FP DEMO $a, convert like 0512 (VIP EA + Telegram copier + SMC bot); do NOT close/modify open V9 positions.
Done now: V9 production timer abutron-v9-production-fp-$a.timer stopped + disabled (service was inactive). Open V9 positions untouched (broker SL/TP stay); V9 bridge EA still attached.
NOT done: terminal restart / EA swap (needs the terminal flat: fp-restart flat guard + rule "never restart MT5 terminals with open positions").
Backup: orig/ (V9 units + drop-ins, worker drop-ins, worker unit, handoff ExecStart, chart01.chr, position-stop-risk, worker-health, unit states).
REVERT: bash $B/REVERT.sh
M
  systemctl stop abutron-v9-production-fp-$a.timer; systemctl disable abutron-v9-production-fp-$a.timer 2>&1 | tail -1
  echo "V9 timer after: active=$(systemctl is-active abutron-v9-production-fp-$a.timer) enabled=$(systemctl is-enabled abutron-v9-production-fp-$a.timer) service=$(systemctl is-active abutron-v9-production-fp-$a.service)" | tee -a $B/MANIFEST
  (cd $B && find . -type f ! -name SHA256SUMS -exec sha256sum {} + > SHA256SUMS)
  echo "== $a backup $B"; cat $B/orig/unit-states.txt
done
