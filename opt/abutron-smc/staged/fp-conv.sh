#!/bin/bash
# FP DEMO V9 -> VIP copier EA conversion WITH OPEN V9 POSITIONS (David 8 Dec 2026 21:53 SAST approved the restart and the bypass of the open-position check).
# Usage: fp-conv.sh <1636|1622|2582> check|go|verify|revert      Never closes/modifies a position: it only restarts the terminal worker; positions keep their broker SL/TP.
set -u; export TZ=Africa/Johannesburg
A=${1:?acct}; MODE=${2:-check}
declare -A CID=([1636]=80cf848587fcec6311dd93560c1c46c6 [1622]=14eef404262094655b2040c8ced86a53 [2582]=6c396441ac5d4b76b2f1ffaf2951beb3)
C=${CID[$A]:?bad acct}; B=$(ls -d /root/backups/fp$A-vip-*T185224Z | head -1); TS=${B##*-}
U=abutron-client-mt5-$C.service; ST=/var/lib/private/abutron-client-mt5-$C/terminal; FILES=$ST/MQL5/Files; CH=$ST/MQL5/Profiles/Charts/Default/chart01.chr
CRED=/var/lib/abutron-client-mt5-manager/credentials/$C.cred
DROP=/etc/systemd/system/abutron-client-mt5-$C.service.d/96-fp$A-vip-$TS.conf
H=/opt/apex-client-mt5-handoff-v117-trailoff-vip-$A-$TS
blocked_min() { local h m; h=$((10#$(date -d @$1 +%H))); m=$((10#$(date -d @$1 +%M)))
  (( m>=55 || m<=5 )) && return 0; (( m>=13 && m<=17 )) && return 0; (( m>=43 && m<=47 )) && return 0; (( m>=28 && m<=36 )) && return 0; (( h==22 && m>=50 )) && return 0; (( h==23 && m<=5 )) && return 0; return 1; }
guard() { local now i; now=$(date +%s); for i in 0 60 120 180 240; do if blocked_min $((now+i)); then echo "WINDOW-GUARD: blocked at $(date -d @$((now+i)) +%H:%M) SAST"; return 1; fi; done; echo "window guard OK at $(date +%H:%M:%S) SAST (+4min clear)"; return 0; }
snap() { python3 - "$FILES" "$1" <<'P'
import json, os, sys, time
F, out = sys.argv[1:3]
names = sorted((n for n in os.listdir(F) if n.startswith("ABUTRON_NATIVE_EXPOSURE_V2_")), key=lambda n: os.stat(os.path.join(F, n)).st_mtime)
p = os.path.join(F, names[-1]); age = time.time() - os.stat(p).st_mtime
d = json.load(open(p)); pos = {str(x["ticket"]): dict(sym=x["symbol"], dir=x["direction"], vol=x["volume"], entry=x["entry"], sl=x["sl"], tp=x["tp"]) for x in d["positions"]}
snap = dict(t=int(time.time()), age=round(age, 1), equity=d.get("equity"), n=len(pos), positions=pos)
if out != "-": json.dump(snap, open(out, "w"), indent=1)
print("age=%.0fs equity=%s positions=%d" % (age, d.get("equity"), len(pos)))
for k, v in pos.items(): print("  %s %s %s %s @%s SL %s TP %s" % (k, v["sym"], v["dir"], v["vol"], v["entry"], v["sl"], v["tp"]))
sys.exit(0 if age < 30 else 5)
P
}
cmp_pos() { python3 - "$B/pre-restart-positions.json" "$1" <<'P'
import json, sys
a = json.load(open(sys.argv[1]))["positions"]; b = json.load(open(sys.argv[2]))["positions"]; ok = True
for k, v in a.items():
    w = b.get(k)
    if not w: print("MISSING", k, v); ok = False
    elif any(abs(float(v[f]) - float(w[f])) > 1e-9 for f in ("vol", "entry", "sl", "tp")) or v["sym"] != w["sym"] or v["dir"] != w["dir"]: print("CHANGED", k, v, w); ok = False
    else: print("same", k, v["sym"], v["dir"], v["vol"], "SL", v["sl"], "TP", v["tp"])
for k in b:
    if k not in a: print("NEW (not in pre-snapshot)", k, b[k])
print("POSITIONS_UNCHANGED" if ok else "POSITIONS_DIFFER"); sys.exit(0 if ok else 6)
P
}
restart_worker() {
  local T1 i ok=0 hb; systemctl stop $U; for i in $(seq 1 40); do if [ "$(systemctl is-active $U 2>/dev/null)" != active ] && ! ps -eo args | grep -F "abutron-client-mt5-$C" | grep -q terminal64; then break; fi; sleep 1; done
  sleep 6; T1=$(date +%s)
  if [ "$(systemctl is-active $U 2>/dev/null)" != active ]; then echo "relaunch (systemd-run) $(date +%H:%M:%S) SAST"; systemctl reset-failed $U >/dev/null 2>&1
    systemd-run --collect --unit=abutron-client-mt5-$C --property=Type=exec --property=DynamicUser=yes --property=StateDirectory=abutron-client-mt5-$C --property=RuntimeDirectory=abutron-client-mt5-$C \
     --property=LoadCredentialEncrypted=mt5:$CRED --property=ProtectSystem=strict --property=ProtectHome=yes --property=PrivateTmp=yes --property=PrivateDevices=yes --property=NoNewPrivileges=yes \
     --property=MemoryMax=1800M --property=TasksMax=170 --property=UMask=0077 --property=SupplementaryGroups=abutron-fp-boot-assets /usr/bin/python3 -B /opt/apex-client-mt5/worker_feed_v8_fp_handoff.py >/dev/null 2>&1
  else echo "manager already relaunched the worker"; fi
  for i in $(seq 1 90); do sleep 5
    [ "$(systemctl is-active $U 2>/dev/null)" = active ] || { echo "unit not active (poll $i)"; continue; }
    hb=$(python3 -c "import json;d=json.load(open('/var/lib/private/abutron-client-mt5-$C/worker-health.json'));print(d.get('status'),d.get('heartbeat_fresh'))" 2>/dev/null)
    [ "$hb" = "CONNECTED True" ] || continue
    if [ "$1" = vip ]; then
      iconv -f UTF-16 -t UTF-8 $CH 2>/dev/null | grep -q "name=AbutronFPVipCopierV1" || continue
      [ -f $FILES/ABXVP_STATE_V1.txt ] && [ "$(stat -c %Y $FILES/ABXVP_STATE_V1.txt)" -ge "$T1" ] && grep -q "^VERSION.FP1.0[1-9]" $FILES/ABXVP_STATE_V1.txt && { ok=1; break; }
    else
      iconv -f UTF-16 -t UTF-8 $CH 2>/dev/null | grep -q "name=AbutronFPNativeOrderBridgeV101" && { ok=1; break; }
    fi
  done
  echo "restart verify ok=$ok health=$hb at $(date +%H:%M:%S) SAST"; return $((1-ok)); }
case $MODE in
check) guard; echo "drop-in present: $([ -f $DROP ] && echo yes || echo no); handoff: $([ -d $H ] && echo yes || echo no); V9 timer: $(systemctl is-active abutron-v9-production-fp-$A.timer)"; snap -; echo "chart01 EA: $(iconv -f UTF-16 -t UTF-8 $CH | grep -o '^name=Abutron[A-Za-z0-9]*' | tr -d '\r' | head -1)";;
go)
  guard || exit 2
  [ -f $H/worker_feed_v8_fp_handoff.py ] || { echo "ABORT: handoff copy missing"; exit 4; }
  (cd /usr/local/lib/abutron-fp-vip-demos && sha256sum -c --quiet SHA256SUMS) || { echo "ABORT: VIP release hash mismatch"; exit 4; }
  echo "pre-restart snapshot:"; snap $B/pre-restart-positions.json || { echo "ABORT: snapshot stale/failed"; exit 5; }
  P0=$(python3 -c "import json;print(json.load(open('$B/pre-restart-positions.json'))['n'])"); echo "OPEN POSITIONS LEFT OPEN: $P0 (approved restart with open positions; flat guard bypassed by David 21:53 SAST)"
  systemctl is-active abutron-v9-production-fp-$A.timer | grep -q '^inactive' || { echo "ABORT: V9 timer still active"; exit 4; }
  install -m 644 -o root -g root /dev/stdin $DROP <<E1
# FP DEMO $A: V9 bridge detached, VIP copier EA on chart01 (David 8 Dec 2026 21:53 SAST: restart now with open V9 positions left open). REVERT: bash $B/REVERT.sh
[Service]
ExecStart=
ExecStart=/usr/bin/python3 -B $H/worker_feed_v8_fp_handoff.py
E1
  systemctl daemon-reload
  restart_worker vip; rc=$?; echo "rc=$rc"
  echo "--- post-restart positions"; for i in 1 2 3 4 5 6; do snap $B/post-restart-positions.json && break; sleep 5; done
  cmp_pos $B/post-restart-positions.json; echo "positions rc=$?"
  echo "chart01 EA: $(iconv -f UTF-16 -t UTF-8 $CH | grep -o '^name=Abutron[A-Za-z0-9]*' | tr -d '\r' | head -1)"; grep -E '^(VERSION|ENABLED|KILLED|MAXLOT)' $FILES/ABXVP_STATE_V1.txt | tr -d '\r' | tr '\t' '=' | tr '\n' ' '; echo;;
verify) snap $B/post-restart-positions.json; cmp_pos $B/post-restart-positions.json; echo "chart01 EA: $(iconv -f UTF-16 -t UTF-8 $CH | grep -o '^name=Abutron[A-Za-z0-9]*' | tr -d '\r' | head -1)";;
revert)
  guard || { [ "${FORCE:-0}" = 1 ] || exit 2; }
  rm -f $DROP; systemctl daemon-reload; systemctl enable --now abutron-v9-production-fp-$A.timer 2>&1 | tail -1
  if [ "${RESTART:-0}" = 1 ]; then restart_worker bridge; echo "rc=$?"; else echo "drop-in removed + V9 timer re-enabled; terminal NOT restarted (run with RESTART=1 to put the V9 bridge back, positions stay open)"; fi;;
esac
