#!/bin/bash
# DRAFT - NOT RUN. Platform reliability fixes F1-F5 (evidence/read-only producers only).
# Run on root@<server-ip> only after David approves each item. Never touches MT5 terminals,
# CRM switches/ACK rows, orders, or live accounts. F6 (MT5 manager) is separate: APPLY-F6.sh.
set -euo pipefail
TS=$(date -u +%Y%m%dT%H%M%SZ); B=/root/backups/platform-reliability-$TS; mkdir -p $B/files
OFFSIB=$(ls -d /opt/abutron-v9-native-runtime-offsib-2026* | grep -v futuretol | head -1)
NEW=/opt/abutron-v9-native-runtime-offsib-futuretol-20261201
RECON=/opt/apex-client-mt5/fpmarkets-execution
DUAL=/usr/local/sbin/abutron-fp-dual-native-reconcile-ro
TRAIL=/usr/local/sbin/abutron-broker-trailing-proof-ro
DI=/etc/systemd/system
# ---- backup
for f in $RECON/fp_native_reconcile_readonly.py $RECON/fp_native_reconcile_readonly_1622.py \
         $RECON/fp_native_reconcile_readonly_1636.py $RECON/fp_native_reconcile_readonly_2582.py \
         $DUAL $TRAIL $OFFSIB/native_owner_risk_publisher.py; do
  cp -a "$f" "$B/files/$(echo $f | tr / _)"; done
sha256sum $B/files/* > $B/SHA256SUMS
# ---- F1 owner-risk publisher: future-mtime tolerance (-3 s, same as the rest of the file); upper bounds unchanged
cp -a "$OFFSIB" "$NEW"
P=$NEW/native_owner_risk_publisher.py
sed -i 's/    if not 0 <= now - st.st_mtime < limit:/    if not -3 <= now - st.st_mtime < limit:/' $P
sed -i 's/or not 0 <= now - float(worker.get("verified_at", 0)) < OFF_SIBLING_MAX_AGE):/or not -3 <= now - float(worker.get("verified_at", 0)) < OFF_SIBLING_MAX_AGE):/' $P
sed -i 's/or not 0 <= now - int(ready\[5\]) < OFF_SIBLING_MAX_AGE):/or not -3 <= now - int(ready[5]) < OFF_SIBLING_MAX_AGE):/' $P
sed -i 's/                0 <= now - qa_st.st_mtime <= 130/                -3 <= now - qa_st.st_mtime <= 130/' $P
[ "$(grep -cE '(^|[^-])0 <= now - ' $P)" = 0 ] || { echo "F1 patch incomplete"; exit 1; }
python3 -m py_compile $P
cat > $DI/abutron-customer-wide-risk-readonly.service.d/96-futuretol-20261201.conf <<CONF
# 2026-12-01 (owner approved David <time SAST>): publisher copy that accepts evidence files written up to 3 s
# AFTER the run's reference time (was 0 s on the OFF-sibling path -> false OFF_SIBLING_NATIVE_FILE_STALE).
# Max-age limits unchanged. Revert: bash $B/REVERT
[Service]
ExecStart=
ExecStart=/usr/bin/python3 -B $NEW/native_owner_risk_publisher.py
CONF
# ---- F2 per-account FP reconcilers: same future-mtime fix for the 2 s bridge proof (18 s max unchanged)
for f in $RECON/fp_native_reconcile_readonly.py $RECON/fp_native_reconcile_readonly_1622.py \
         $RECON/fp_native_reconcile_readonly_1636.py $RECON/fp_native_reconcile_readonly_2582.py; do
  sed -i 's/or not 0<=now-p.stat().st_mtime<=18:/or not -3<=now-p.stat().st_mtime<=18:/' $f
  grep -q 'not -3<=now-p.stat().st_mtime<=18' $f; python3 -m py_compile $f; done
# ---- F3 1622 APEX1.1 publisher: same feed ordering drop-in 0512/1636 already have
mkdir -p $DI/abutron-apex11-fp-1622-account-publisher-ro.service.d
cp -a $DI/abutron-apex11-fp-0512-account-publisher-ro.service.d/15-native-feed-before-publisher.conf \
      $DI/abutron-apex11-fp-1622-account-publisher-ro.service.d/15-native-feed-before-publisher.conf
# ---- F4 dual reconcile: retry window 7 s -> 16 s (history publishers run every ~15 s); timeout 35 -> 75 s
sed -i 's/            for attempt in range(3):/            for attempt in range(4):/; s/                    if attempt<2:/                    if attempt<3:/; s/                        time.sleep((2,5)\[attempt\])/                        time.sleep((2,5,9)[attempt])/' $DUAL
python3 -m py_compile $DUAL
mkdir -p $DI/abutron-fp-dual-native-reconcile-ro.service.d
printf '[Service]\nTimeoutStartSec=75\n' > $DI/abutron-fp-dual-native-reconcile-ro.service.d/20-retry-window-20261201.conf
# ---- F5 trailing proof: one re-read 3 s later per FP account (history/recon snapshot race); timeout 15 -> 40 s
python3 - "$TRAIL" <<'PY'
import sys;p=sys.argv[1];s=open(p).read()
old="""        try:results.append(fp(suffix,cid,history,recon))
        except Exception as e:results.append({'broker':'FP Markets','account_suffix':suffix,'status':'NOT_VERIFIED','reason':str(e)[:90]})"""
new="""        try:results.append(fp(suffix,cid,history,recon))
        except Exception:
            time.sleep(3)
            try:results.append(fp(suffix,cid,history,recon))
            except Exception as e:results.append({'broker':'FP Markets','account_suffix':suffix,'status':'NOT_VERIFIED','reason':str(e)[:90]})"""
assert s.count(old)==1; open(p,'w').write(s.replace(old,new))
PY
python3 -m py_compile $TRAIL
mkdir -p $DI/abutron-broker-trailing-proof-ro.service.d
printf '[Service]\nTimeoutStartSec=40\n' > $DI/abutron-broker-trailing-proof-ro.service.d/20-retry-20261201.conf
systemctl daemon-reload   # all units are timer-driven oneshots: no restarts needed
# ---- MANIFEST / REVERT
cat > $B/MANIFEST <<M
platform-reliability $TS: F1 publisher copy $NEW + drop-in 96-futuretol; F2 4 reconcilers -3 s lower bound;
F3 1622 apex11 feed-ordering drop-in; F4 dual reconcile retries+timeout; F5 trailing-proof retry+timeout.
No MT5 terminal, CRM switch/ACK, order, EA or live-account change. Originals in files/ (SHA256SUMS).
M
cat > $B/REVERT <<R
#!/bin/bash
set -e
rm -f $DI/abutron-customer-wide-risk-readonly.service.d/96-futuretol-20261201.conf
rm -f $DI/abutron-apex11-fp-1622-account-publisher-ro.service.d/15-native-feed-before-publisher.conf
rm -f $DI/abutron-fp-dual-native-reconcile-ro.service.d/20-retry-window-20261201.conf
rm -f $DI/abutron-broker-trailing-proof-ro.service.d/20-retry-20261201.conf
cd $B/files && sha256sum -c ../SHA256SUMS
for f in $RECON/fp_native_reconcile_readonly.py $RECON/fp_native_reconcile_readonly_1622.py $RECON/fp_native_reconcile_readonly_1636.py $RECON/fp_native_reconcile_readonly_2582.py $DUAL $TRAIL; do cp -a "$B/files/\$(echo \$f | tr / _)" "\$f"; done
systemctl daemon-reload
echo reverted   # $NEW left in place (unused) for audit
R
chmod 700 $B/REVERT; echo "backup+revert: $B"
