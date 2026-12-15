set -euo pipefail
TS=$(date -u +%Y%m%dT%H%M%SZ); BK=/root/backups/0512-ack-risk2-$TS; mkdir -p $BK/orig $BK/new
D=/etc/systemd/system; DB=$(cat /root/.dc4_bdir)
# live hash baseline
hashlive(){ { ls -d $D/*5274* $D/*9392* $D/*0322* $D/*6310* $D/*5176* $D/abutron-fpmarkets-native-feed.* 2>/dev/null; } | while read p; do find $p -type f -o -type l; done | sort -u | xargs sha256sum; find /opt/apex-client-mt5-fpack-v117-*[0-9] /opt/apex-client-mt5-fpack-v115-* /opt/apex-client-mt5-fpack-v116-* -type f | sort | xargs sha256sum; }
hashlive > $BK/live.before.sha256
echo "live files hashed: $(wc -l < $BK/live.before.sha256)"
cp -a $DB/APPLY_B.sh $BK/orig/APPLY_B.sh
cp -a /opt/apex-client-mt5-fpack-v117-0512r060-*/fpmarkets-execution/fp_demo_activation_ack.py $BK/orig/ack-0512-r060.py
# new script copies (new dirs; old dirs untouched)
NEW0=/opt/apex-client-mt5-fpack-v117-0512r200-$TS
NEWT=/opt/apex-client-mt5-fpack-v117-risk2tol-$TS
BASE=$(ls -d /opt/apex-client-mt5-fpack-v117-*[0-9])
mkdir -p $NEW0/fpmarkets-execution $NEWT/fpmarkets-execution
cp -a /opt/apex-client-mt5-fpack-v117-0512r060-*/fpmarkets-execution/*.py $NEW0/fpmarkets-execution/
sed -i "s/'InpRiskFraction=0.60' not in preset/'InpRiskFraction=2.0' not in preset/" $NEW0/fpmarkets-execution/fp_demo_activation_ack.py
cp -a $BASE/fpmarkets-execution/*.py $NEWT/fpmarkets-execution/
# tolerant (0.20 OR 2.0) for 1622/1636/2582 — works before and after the terminal reload
for a in 1622 1636 2582; do
  f=$NEWT/fpmarkets-execution/fp_demo_activation_ack_$a.py
  sed -i "s/'InpRiskFraction=0.20' not in preset/not ('InpRiskFraction=0.20' in preset or 'InpRiskFraction=2.0' in preset)/" $f
done
rm -f $NEWT/fpmarkets-execution/fp_demo_activation_ack.py
python3 -m py_compile $NEW0/fpmarkets-execution/fp_demo_activation_ack.py $NEWT/fpmarkets-execution/fp_demo_activation_ack_*.py
find $NEW0 $NEWT -name __pycache__ -prune -exec rm -rf {} \;
diff -r /opt/apex-client-mt5-fpack-v117-0512r060-*/fpmarkets-execution $NEW0/fpmarkets-execution > $BK/diff-0512.txt || true
diff -r $BASE/fpmarkets-execution $NEWT/fpmarkets-execution > $BK/diff-3accts.txt || true
# drop-ins
Z=$(printf 'z%.0s' $(seq 1 40))   # sorts after the 30-z p39 drop-in
cat > $BK/new/$Z-0512-risk2-ack-$TS.conf <<EOC
# 2026-12-04 (David ack-fix): 0512 ACK expects EA InpRiskFraction=2.0 (EA raised to 2% by dailycap4-ea2 APPLY_B). Revert: bash $BK/REVERT.sh
[Service]
ExecStart=
ExecStart=/opt/abutron-v9-brain/.venv-a88f373/bin/python -B $NEW0/fpmarkets-execution/fp_demo_activation_ack.py
EOC
for a in 1622 1636 2582; do cat > $BK/new/$Z-$a-risk2-ack-$TS.conf <<EOC
# 2026-12-04 (David ack-fix): $a ACK accepts EA InpRiskFraction 0.20 or 2.0, installed by APPLY_B with the 2% EA reload. Revert: bash $BK/REVERT.sh
[Service]
ExecStart=
ExecStart=/opt/abutron-v9-brain/.venv-a88f373/bin/python -B $NEWT/fpmarkets-execution/fp_demo_activation_ack_$a.py
EOC
done
# REVERT
cat > $BK/REVERT.sh <<EOC
set -u
D=/etc/systemd/system
for a in 0512 1622 1636 2582; do s=fp-demo-native-activation-ack; [ \$a = 0512 ] || s=\$s-\$a; rm -f \$D/\$s.service.d/*-\$a-risk2-ack-*.conf \$D/\$s.service.d/*-0512-risk2-ack-$TS.conf; done
install -m 644 -o root -g root $BK/orig/APPLY_B.sh $DB/APPLY_B.sh 2>/dev/null || cp -a $BK/orig/APPLY_B.sh $DB/APPLY_B.sh
systemctl daemon-reload; echo reverted 0512-ack-risk2-$TS "(0512 ACK expects 0.60 again; EA stays at 2% so it would BLOCK again - revert EA via dailycap4 REVERT too)"
EOC
# patched APPLY_B: install ack drop-in per account before the terminal restart
python3 - "$DB" "$BK" "$TS" "$Z" <<'EOP'
import sys
DB,BK,TS,Z=sys.argv[1:5]
s=open(DB+"/APPLY_B.sh").read()
old="  install -m 644 -o root -g root $B/new/term-$a.conf"
assert s.count(old)==1
ins=('  if [ "$a" != 0512 ] && [ -f %s/new/%s-$a-risk2-ack-%s.conf ]; then install -m 644 -o root -g root %s/new/%s-$a-risk2-ack-%s.conf $D/fp-demo-native-activation-ack-$a.service.d/; fi  # ACK expectation (accepts 0.20 or 2.0) staged before EA reload\n'%(BK,Z,TS,BK,Z,TS))
s=s.replace(old,ins+old)
open(BK+"/new/APPLY_B.patched.sh","w").write(s)
EOP
bash -n $BK/new/APPLY_B.patched.sh
diff $DB/APPLY_B.sh $BK/new/APPLY_B.patched.sh > $BK/diff-APPLY_B.txt || true
cat > $BK/MANIFEST <<EOC
0512-ack-risk2 $TS (UTC). Fix 0512 activation ACK blocked FP_V9_ACCOUNT_RISK_INPUT_MISMATCH after dailycap4-ea2 raised EA InpRiskFraction 0.60->2.0 (ACK script required 'InpRiskFraction=0.60').
New: $NEW0 (0512 ACK copy expecting 2.0), $NEWT (1622/1636/2582 ACK copies accepting 0.20 or 2.0, staged only), drop-ins under $BK/new, patched APPLY_B in $BK/new (installed over $DB/APPLY_B.sh; original in orig/).
Live accounts/feed collector/CRM untouched. Live hash baseline: live.before.sha256.
EOC
# install
install -m 644 -o root -g root $BK/new/$Z-0512-risk2-ack-$TS.conf $D/fp-demo-native-activation-ack.service.d/
cp $BK/new/APPLY_B.patched.sh $DB/APPLY_B.sh.tmp && chmod --reference=$BK/orig/APPLY_B.sh $DB/APPLY_B.sh.tmp && mv $DB/APPLY_B.sh.tmp $DB/APPLY_B.sh
(cd $BK && find . -type f ! -name SHA256SUMS | sort | xargs sha256sum > SHA256SUMS)
echo $TS > /root/.ack_risk2_ts
echo "installed $(date +%T) UTC at $BK"
