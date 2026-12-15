#!/bin/bash
# smc-fvg-entry deploy (David Walker 9 Dec 2026 09:56 SAST approval). Phase 1 = backup+stage+test (no restart). Phase 2 = restart with state fix.
set -euo pipefail
PH=$1; STG=/opt/abutron-smc/staged/fvg-entry
if [ "$PH" = 1 ]; then
  TS=$(date -u +%Y%m%dT%H%M%SZ); B=/root/backups/smc-fvg-entry-$TS; mkdir -p $B; chmod 700 $B
  cp -p /opt/abutron-smc/smc_bot.py /opt/abutron-smc/smc_core.py /opt/abutron-smc/replay.py $B/
  cp -p /etc/abutron/smc-bot.env $B/smc-bot.env; cp -p /etc/systemd/system/abutron-smc-bot.service $B/
  cat > $B/MANIFEST <<EOF
smc-fvg-entry backup $TS (UTC). David Walker 9 Dec 2026 09:56 SAST: SMC bot entries = CHoCH on close (k=1 internal), FVG/IFVG M5+M15 retest + engulfing, market from discount/premium; cancel unfilled limit at TP1; skip after copier NOW entry.
Files backed up: smc_bot.py smc_core.py replay.py (from /opt/abutron-smc), smc-bot.env (/etc/abutron), abutron-smc-bot.service. smc_state.json is copied at restart time as smc_state.json.pre (phase 2).
Added: /opt/abutron-smc/smc_fvg.py, /opt/abutron-smc/tests/ (offline tests + replay). Unchanged: copier.py, tgparse.py, MT5 terminals, orders/positions, switches, kill/allow files.
EOF
  cat > $B/REVERT.sh <<EOF
#!/bin/bash
# Restores the pre-FVG SMC bot. Restart only outside HH:55-HH:05, :13-:17, :43-:47, 22:50-23:05 SAST. Never touches MT5 terminals/orders.
set -e
systemctl stop abutron-smc-bot
cp -p $B/smc_bot.py $B/smc_core.py $B/replay.py /opt/abutron-smc/
cp -p $B/smc-bot.env /etc/abutron/smc-bot.env
rm -f /opt/abutron-smc/smc_fvg.py
systemctl start abutron-smc-bot
echo reverted
EOF
  chmod 700 $B/REVERT.sh; (cd $B && sha256sum smc_bot.py smc_core.py replay.py smc-bot.env abutron-smc-bot.service MANIFEST REVERT.sh > SHA256SUMS)
  echo $B > $STG/BACKUP_DIR
  cd $STG && sha256sum -c STAGED_SUMS
  mkdir -p /opt/abutron-smc/tests/new; cp -p $STG/smc_bot.py $STG/smc_fvg.py $STG/test_smc_fvg.py $STG/replay_fvg.py /opt/abutron-smc/tests/new/; cp -p /opt/abutron-smc/smc_core.py /opt/abutron-smc/tests/new/; cp -p $STG/bars.json /opt/abutron-smc/tests/
  cd /opt/abutron-smc/tests/new && /opt/abutron-smc/venv/bin/python -B test_smc_fvg.py | tail -3
  cd $STG && /opt/abutron-smc/venv/bin/python -B -c "import sys; sys.path.insert(0,'$STG'); import smc_bot as B; print('import ok', B.ENTRY_MODE, B.CHOCH_K, B.NEED_M15, B.ACCTS)"
  echo PHASE1_OK $B
fi
if [ "$PH" = 2 ]; then
  B=$(cat $STG/BACKUP_DIR); NOWT=$(date +%s); NEED=$2
  systemctl stop abutron-smc-bot; sleep 1
  cp -p /var/lib/abutron-tg/smc_state.json $B/smc_state.json.pre; (cd $B && sha256sum smc_state.json.pre >> SHA256SUMS)
  /opt/abutron-smc/venv/bin/python -B - <<'PY'
import json, os, datetime as dt
p = "/var/lib/abutron-tg/smc_state.json"; s = json.load(open(p)); g = s["sigs"].get("pat:10454")
if g:
    g.pop("accts", None); g["done"] = "TAKEN_CANCELLED_BY_OWNER_pt454u"; g.setdefault("closed", dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"))
    if not g.get("closed"): g["closed"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    g["dead"] = sorted(set(g.get("dead", [])) | {"1:1796802000", "F1:1796801700"})
    s["setups"]["1:1796802000"] = "pat:10454"; s["setups"]["F1:1796801700"] = "pat:10454"
    g["consumed_note"] = "setup consumed: limits removed by owner 9 Dec 10:03 SAST; never re-place"
tmp = p + ".tmp"; open(tmp, "w").write(json.dumps(s, default=str)); os.replace(tmp, p); print("state fixed", g and g["done"], g and g.get("closed"))
PY
  sed "s/__DEPLOY_T__/$NOWT/" $STG/smc_bot.py > /opt/abutron-smc/smc_bot.py.new && install -m 644 /opt/abutron-smc/smc_bot.py.new /opt/abutron-smc/smc_bot.py && rm /opt/abutron-smc/smc_bot.py.new
  install -m 644 $STG/smc_fvg.py /opt/abutron-smc/smc_fvg.py
  grep -q '^SMC_ENTRY_MODE=' /etc/abutron/smc-bot.env || cat >> /etc/abutron/smc-bot.env <<EOF
# David Walker 9 Dec 2026 09:56 SAST (all accounts incl. ULTIMA): entries like his manual method. Revert: bash $B/REVERT.sh (or SMC_ENTRY_MODE=ob + restart)
# CHoCH = close of the M5 bar breaking the last internal swing (k=1); entry = engulfing (M1/M5) on the first retest of the impulse FVG/IFVG (M5 + M15), market, only from discount (buys)/premium (sells)
SMC_ENTRY_MODE=fvg
SMC_CHOCH_K=1
SMC_FVG_NEED_M15=$NEED
SMC_FVG_TOL_ATR=0.25
SMC_MAX_CHASE=1.0
EOF
  systemctl start abutron-smc-bot; sleep 12; systemctl is-active abutron-smc-bot
  grep SMC_START /var/lib/abutron-tg/smc.jsonl | tail -1 | cut -c1-300
  tail -4 /var/lib/abutron-tg/smc.jsonl | cut -c1-300
  echo RESTARTED_AT_UTC $(date -u -d @$NOWT +%FT%TZ) TP1_CANCEL_FROM $NOWT
fi
