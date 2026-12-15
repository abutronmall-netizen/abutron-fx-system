#!/bin/bash
set -euo pipefail
export TZ=Africa/Johannesburg
H=$(date +%H); M=$(date +%M)
if [ "$M" -ge 55 ] || [ "$M" -le 5 ]; then echo "ABORT: within HH:55-HH:05"; exit 3; fi
if [ "$((10#$H*60+10#$M))" -ge $((17*60+55)) ] && [ "$((10#$H*60+10#$M))" -lt $((18*60+5)) ]; then echo ABORT window; exit 3; fi
PY=/opt/abutron-v9-brain/.venv-a88f373/bin/python
S=/root/staging/crm-ackstale-fix-20261201T224036Z/fix
TS=$(date -u +%Y%m%dT%H%MZ)
P37_0512=$(ls -d /opt/abutron-v9-fp13-p37-ob-0512-*)
P37_DEM=$(ls -d /opt/abutron-v9-fp13-p37-ob-demos-*)
N0512=/opt/abutron-v9-fp13-p38-ackretry-0512-$TS
NDEM=/opt/abutron-v9-fp13-p38-ackretry-demos-$TS
B=/root/backups/p38-ackretry-$TS
mkdir -p $B
for pair in "$P37_0512:$N0512" "$P37_DEM:$NDEM"; do
  src=${pair%%:*}; dst=${pair##*:}
  cp -a "$src" "$dst"
  cp $S/src/abutron/agent/crm_retry.py $dst/src/abutron/agent/crm_retry.py
  cp $S/src/abutron/agent/production_fp_demo.py $dst/src/abutron/agent/production_fp_demo.py
  mkdir -p $dst/tests; cp $S/tests/test_crm_retry.py $dst/tests/
  find $dst -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
  (cd $dst && $PY -B -m py_compile src/abutron/agent/crm_retry.py src/abutron/agent/production_fp_demo.py)
  echo "--- tests $(basename $dst)"
  (cd $dst && PYTHONPATH=$dst/src $PY -B -m unittest tests.test_crm_retry 2>&1 | tail -4)
  (cd $dst && PYTHONPATH=$dst/src $PY -B -c "import abutron.agent.production_fp_demo as m, abutron.agent.crm_retry as r; assert callable(m.run) and r.configured_max_wait()==50.0; print('import-ok')")
  find $dst -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
  echo "--- diff vs $(basename $src)"
  diff -rq "$src" "$dst" | grep -v __pycache__ || true
done
D=/etc/systemd/system
ZZ=zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz
{ echo '#!/bin/bash'; echo 'set -e'; } > $B/REVERT.sh
{ echo "p38 CRM ACK bounded retry applied $(date -Is)"; echo "new trees: $N0512 $NDEM"; echo "based on: $P37_0512 $P37_DEM"; echo "prior state: runners used the p37 trees above (drop-ins unchanged)"; echo "drop-ins:"; } > $B/MANIFEST
FILES=""
for acct in 0512 1622 1636 2582; do
  tree=$NDEM; [ $acct = 0512 ] && tree=$N0512
  f=$D/abutron-v9-production-fp-$acct.service.d/$ZZ-p38-ackretry-$acct-$TS.conf
  cat > $f <<CONF
# $TS CRM ACK-stale bounded fail-closed retry on FP DEMO $acct (David approved 17:27 SAST 2 Dec). Built on p37 (p34 scalp/p35 gate/p36 SMC/p37 OB intact).
# Re-runs the full fresh CRM/ACK/switch check every 10 s for <=50 s, only for transient ACK/binding codes and only while desired switch is ON. Never sends without a fresh pass.
# REVERT: bash $B/REVERT.sh   (behaviour-only off switch: Environment=ABUTRON_CRM_RETRY_MAX_WAIT_S=0)
[Service]
WorkingDirectory=$tree
Environment=PYTHONPATH=$tree/src
Environment=ABUTRON_CRM_RETRY_MAX_WAIT_S=50
CONF
  chmod 644 $f
  echo "rm -f $f" >> $B/REVERT.sh
  echo "  $acct -> $f (tree $tree)" >> $B/MANIFEST
  FILES="$FILES $f"
done
echo 'systemctl daemon-reload' >> $B/REVERT.sh
echo 'echo "reverted: runners use p37 trees again from their next run (no restart, MT5 untouched). New p38 trees left in /opt (unused)."' >> $B/REVERT.sh
chmod +x $B/REVERT.sh
(sha256sum $FILES $B/REVERT.sh $N0512/src/abutron/agent/crm_retry.py $N0512/src/abutron/agent/production_fp_demo.py $NDEM/src/abutron/agent/production_fp_demo.py $P37_0512/src/abutron/agent/production_fp_demo.py) > $B/SHA256SUMS
echo "MANIFEST+SHA256SUMS+REVERT.sh in $B"
systemctl daemon-reload
echo "applied TS=$TS"
echo $B > /tmp/p38_last_backup
