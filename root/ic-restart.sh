#!/bin/bash
# IC demo terminal restart for MAX_OPEN=4 EA. Usage: ic-restart.sh check|go|rollback <label> <cid>
set -u
export TZ=Africa/Johannesburg
MODE=$1; L=$2; C=$3
B=/root/backups/ic-maxopen4-20261206T200611Z
NEWEX=$B/new/AbutronICDemoTraderV1.ex5; NEWMQ=$B/new/AbutronICDemoTraderV1.mq5
OLDEX=$B/orig/src-AbutronICDemoTraderV1.ex5; OLDMQ=$B/orig/src-AbutronICDemoTraderV1.mq5
NEWSHA=c096cdea6e55418f0811cd57769ad9dc84c430517772b831daf2b1e1c37ef9b0
OLDSHA=b423b219ed00c7f3340e7a6fdd09d6e6546a76361caa0aa6218ef3e0867fa905
TPL=/opt/abutron/client-mt5-template-ic/MQL5/Experts/ABUTRON/AbutronICDemoTraderV1.ex5
SRCX=/opt/abutron-ic-demo-trading/mql5/AbutronICDemoTraderV1.ex5
SRCM=/opt/abutron-ic-demo-trading/mql5/AbutronICDemoTraderV1.mq5
U=abutron-client-mt5-$C.service
ST=/var/lib/private/abutron-client-mt5-$C/terminal
FILES=$ST/MQL5/Files
ACC=$FILES/ABXIC_TRADE_ACCOUNT_V1.txt
CRED=/var/lib/abutron-client-mt5-manager/credentials/$C.cred
PRE=$B/pre-restart-$L.txt
M() { sed -E 's/(^|[^0-9])[0-9]{7,8}([^0-9]|$)/\1<num>\2/g' | sed -E 's/(^|[^0-9])[0-9]{7,8}([^0-9]|$)/\1<num>\2/g' | sed -E 's/\b[0-9]{6}([0-9]{4})\b/******\1/g'; }
sha() { sha256sum "$1" | cut -d' ' -f1; }
blocked_min() { # arg: epoch -> 0 if blocked
  local h m; h=$((10#$(date -d @$1 +%H))); m=$((10#$(date -d @$1 +%M)))
  (( m>=55 || m<=5 )) && return 0
  (( m>=13 && m<=17 )) && return 0
  (( m>=43 && m<=47 )) && return 0
  (( m>=28 && m<=36 )) && return 0   # conservative H4+30 / half-hour
  (( h==22 && m>=50 )) && return 0
  return 1
}
guard() { local now i; now=$(date +%s)
  for i in 0 60 120 180; do if blocked_min $((now+i)); then echo "WINDOW-GUARD: blocked at $(date -d @$((now+i)) +%H:%M) SAST"; return 1; fi; done
  echo "window guard OK at $(date +%H:%M:%S) SAST (+3min clear)"; return 0; }
swapfile() { # src dest : atomic replace preserving mode/owner
  local s=$1 d=$2 mode own grp
  mode=$(stat -c %a "$d"); own=$(stat -c %U "$d"); grp=$(stat -c %G "$d")
  install -m "$mode" -o "$own" -g "$grp" "$s" "$d.new.$$" && mv -f "$d.new.$$" "$d"; }
posids() { grep -E '^POS	' "$1" | cut -f1-7 | sort; }
snapshot() { { grep -E '^(GUARD|TERM_TRADE_ALLOWED|ACCT_TRADE_EXPERT|POSITIONS|POS)	' "$ACC"; } > "$1"; }
launch() {
  systemctl reset-failed $U >/dev/null 2>&1
  systemd-run --collect --unit=abutron-client-mt5-$C \
   --property=Type=exec --property=DynamicUser=yes \
   --property=StateDirectory=abutron-client-mt5-$C --property=RuntimeDirectory=abutron-client-mt5-$C \
   --property=LoadCredentialEncrypted=mt5:$CRED \
   --property=ProtectSystem=strict --property=ProtectHome=yes --property=PrivateTmp=yes \
   --property=PrivateDevices=yes --property=NoNewPrivileges=yes \
   --property=MemoryMax=1800M --property=TasksMax=170 --property=UMask=0077 \
   /usr/bin/python3 -B /opt/abutron-v9-native-runtime/workers/worker_feed_v4.py >/dev/null 2>&1; }
stopunit() {
  systemctl stop $U; local i
  for i in $(seq 1 40); do
    if [ "$(systemctl is-active $U 2>/dev/null)" != active ] && ! pgrep -f "terminal64.exe.*$C|$C.*terminal64.exe" >/dev/null; then
      # make sure no terminal64 process remains in that state dir
      if ! ps -eo args | grep -F "$(basename $(dirname $ST))" | grep -q terminal64; then return 0; fi
    fi; sleep 1; done; return 1; }
verify() { # expectsha t_relaunch
  local EXP=$1 T1=$2 i log ok=0 hb INACT=0 RETRIED=0
  for i in $(seq 1 90); do
    sleep 5
    if [ "$(systemctl is-active $U 2>/dev/null)" != active ]; then
      INACT=$((INACT+1)); echo "unit not active (poll $i)"
      if [ $INACT -ge 2 ] && [ $RETRIED = 0 ] && ! ps -eo args | grep -F "abutron-client-mt5-$C" | grep -q terminal64; then
        RETRIED=1; T1=$(date +%s); echo "UPDATER-RACE: worker ended before EA attach; ONE clean relaunch at $(date +%H:%M:%S) SAST"; launch; INACT=0
      fi
      continue
    fi
    INACT=0
    [ -f "$ACC" ] || continue
    [ "$(stat -c %Y "$ACC")" -ge "$T1" ] || continue
    grep -q '^GUARD	OK' "$ACC" || continue
    grep -q '^TERM_TRADE_ALLOWED	1' "$ACC" || continue
    grep -q '^ACCT_TRADE_EXPERT	1' "$ACC" || continue
    log=$(ls -1 $ST/logs/20*.log 2>/dev/null | tail -1)
    [ -n "$log" ] && iconv -f UTF-16LE -t UTF-8 "$log" 2>/dev/null | grep -q 'AbutronICDemoTraderV1 (EURUSD,M1).*loaded successfully' || continue
    ok=1; break
  done
  T2=$(date +%s); echo "second launch used: $RETRIED"
  echo "second launch used: $RETRIED"; echo "verify poll result ok=$ok at $(date +%H:%M:%S) SAST (after ${i} polls)"
  [ $ok = 1 ] || return 1
  echo "export fresh at: $(date -d @$(stat -c %Y "$ACC") +%H:%M:%S) SAST"
  echo "--- journal expert attach line:"
  iconv -f UTF-16LE -t UTF-8 "$log" | grep -E 'AbutronICDemoTraderV1.*(loaded successfully|removed)|automated trading' | tr -d '\r' | M | cut -c1-200
  echo "--- flags:"; grep -E '^(GUARD|TERM_TRADE_ALLOWED|ACCT_TRADE_EXPERT|POSITIONS)	' "$ACC"
  echo "--- loaded ex5 sha on disk (terminal): $(sha $ST/MQL5/Experts/ABUTRON/AbutronICDemoTraderV1.ex5)  expected: ${EXP:0:8}…"
  [ "$(sha $ST/MQL5/Experts/ABUTRON/AbutronICDemoTraderV1.ex5)" = "$EXP" ] && echo SHA_MATCH || { echo SHA_MISMATCH; return 1; }
  echo "--- positions identical check (ticket,symbol,type,vol,open,SL,TP):"
  if diff <(posids "$PRE") <(posids "$ACC") >/dev/null; then echo POSITIONS_IDENTICAL; else echo POSITIONS_DIFFER; diff <(posids "$PRE") <(posids "$ACC") | M; return 1; fi
  posids "$ACC" | M
  hb=$(ls -1 $FILES/ABUTRON_SESSION_HEARTBEAT_V1_*.txt 2>/dev/null | head -1)
  echo "heartbeat: $(grep -o 'CONNECTED' "$hb" 2>/dev/null | head -1) mtime $(date -d @$(stat -c %Y "$hb") +%H:%M:%S) SAST"
  echo "terminal pid(s): $(pgrep -f terminal64.exe | tr '\n' ' ') uptime-start check:"; for p in $(pgrep -f terminal64.exe); do ps -o pid=,lstart= -p $p | head -1; done
  return 0; }
runner_check() { local T1=$1 i; echo "--- runner abutron-ic-demo-$L"
  for i in $(seq 1 40); do
    if journalctl -u abutron-ic-demo-$L.service --since "@$T1" --no-pager -o cat 2>/dev/null | grep -q '"status": "OK".*PASS_ICMarketsSC-Demo_DEMO'; then echo RUNNER_OK_POST_RESTART; break; fi; sleep 5; done
  journalctl -u abutron-ic-demo-$L.service -n 3 --no-pager -o cat 2>/dev/null | M | cut -c1-400
  systemctl show abutron-ic-demo-$L.service -p Result -p ActiveState --no-pager; }

case $MODE in
check)
  guard; echo "unit: $(systemctl is-active $U)"; echo "cred file present: $([ -f $CRED ] && echo yes || echo NO)"
  echo "template sha: $(sha $TPL | cut -c1-8) src ex5: $(sha $SRCX | cut -c1-8) terminal ex5: $(sha $ST/MQL5/Experts/ABUTRON/AbutronICDemoTraderV1.ex5 | cut -c1-8)"
  echo "src mq5 MAX_OPEN: $(grep -n 'const int MAX_OPEN' $SRCM)"; echo "new sha check: $(sha $NEWEX | cut -c1-8)"
  snapshot /tmp/check-$L.txt; M < /tmp/check-$L.txt; rm -f /tmp/check-$L.txt ;;
go)
  guard || exit 3
  [ "$(systemctl is-active $U)" = active ] || { echo "unit not active; abort"; exit 3; }
  [ -f "$CRED" ] || { echo "no sealed cred; abort"; exit 3; }
  [ "$(sha $NEWEX)" = "$NEWSHA" ] || { echo "staged ex5 sha mismatch; abort"; exit 3; }
  snapshot "$PRE"; chmod 600 "$PRE"; echo "pre-restart snapshot saved ($(grep -c '^POS	' $PRE) positions):"; M < "$PRE"
  echo "--- swap template + shared source"
  [ "$(sha $TPL)" = "$NEWSHA" ] || swapfile $NEWEX $TPL
  [ "$(sha $SRCX)" = "$NEWSHA" ] || swapfile $NEWEX $SRCX
  cmp -s $NEWMQ $SRCM || swapfile $NEWMQ $SRCM
  echo "template $(sha $TPL | cut -c1-8) srcex5 $(sha $SRCX | cut -c1-8) mq5: $(grep 'const int MAX_OPEN' $SRCM)"
  [ "$(sha $TPL)" = "$NEWSHA" ] && [ "$(sha $SRCX)" = "$NEWSHA" ] || { echo "swap verify failed"; exit 4; }
  T0=$(date +%s); echo "STOP at $(date +%H:%M:%S) SAST"
  stopunit || { echo "STOP did not complete cleanly"; exit 5; }
  T1=$(date +%s); launch; sleep 2
  echo "RELAUNCHED at $(date +%H:%M:%S) SAST; unit: $(systemctl is-active $U)"
  if verify $NEWSHA $T1; then
    echo "DOWNTIME (stop -> EA exporting again): $((T2-T0))s  [stop->relaunch $((T1-T0))s]"
    runner_check $T1; echo RESULT_OK
  else echo "DOWNTIME so far: $(( $(date +%s)-T0 ))s"; echo RESULT_FAIL; exit 6; fi ;;
rollback)
  [ "${FORCE:-0}" = 1 ] || guard || exit 3
  echo "--- restore old ex5 everywhere"
  swapfile $OLDEX $TPL; swapfile $OLDEX $SRCX; swapfile $OLDMQ $SRCM
  echo "template $(sha $TPL | cut -c1-8) srcex5 $(sha $SRCX | cut -c1-8) mq5: $(grep 'const int MAX_OPEN' $SRCM)"
  T0=$(date +%s); echo "STOP at $(date +%H:%M:%S) SAST"; stopunit || { echo "stop incomplete"; exit 5; }
  T1=$(date +%s); launch; sleep 2; echo "RELAUNCHED at $(date +%H:%M:%S) SAST"
  if verify $OLDSHA $T1; then echo "DOWNTIME: $((T2-T0))s"; runner_check $T1; echo ROLLBACK_OK; else echo ROLLBACK_FAIL; exit 6; fi ;;
esac
