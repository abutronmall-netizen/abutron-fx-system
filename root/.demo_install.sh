set -euo pipefail
TS=$(cat /root/.demo_sizer_ts); BK=/root/backups/demo-equity-sizer-$TS; STG=$BK/new; D=/etc/systemd/system
LH=$(ls -d /opt/abutron-learner-hook-*T103444Z); AB=/root/backups/0512-ack-risk2-20261204T093049Z
T2=/opt/apex-client-mt5-fpack-v117-risk2tol2-$TS
bash /root/.demo_livecheck.sh $BK/live-before
# positions snapshot (read-only) for the record
date -u +%FT%TZ > $BK/installed_at_utc
mkdir -p /opt/abutron-demo-sizer-$TS && install -m 644 $STG/sizer/demo_sizer.py /opt/abutron-demo-sizer-$TS/demo_sizer.py
rep(){ cp -p "$2" "$2.tmp-$TS"; cat "$1" > "$2.tmp-$TS"; mv -f "$2.tmp-$TS" "$2"; }
rep $STG/ic_demo_runner.py /opt/abutron-ic-demo-trading/ic_demo_runner.py
for t in fp0512 fpdemos; do
  rep $STG/$t/research_os_entry.py $LH/$t/src/abutron/agent/research_os_entry.py
  rep $STG/$t/native_agentic_sizing.py $LH/$t/src/abutron/execution/native_agentic_sizing.py
done
for f in demo-sizer-$TS.env fp-demo-guard34-$TS.env ic-9839-owner-guard34-$TS.env; do install -m 644 -o root -g root $STG/$f /etc/abutron/$f; done
rep $STG/ic-demo-risk-limits-p55.env /etc/abutron/ic-demo-risk-limits-p55.env
for f in $STG/*.conf; do b=$(basename $f); u=${b%%.zz*}; n=${b#$u.}; install -m 644 -o root -g root $f $D/$u.service.d/$n; done
mkdir -p $T2/fpmarkets-execution; install -m 644 $STG/ack/fp_demo_activation_ack_*.py $T2/fpmarkets-execution/
for f in $STG/ack/*.conf; do install -m 644 -o root -g root $f $AB/new/$(basename $f); done
(cd $AB && find . -type f ! -name SHA256SUMS | sort | xargs sha256sum > SHA256SUMS)
systemctl daemon-reload
cat > $BK/REVERT.sh <<EOF
set -u
D=/etc/systemd/system; LH=$LH; B=$BK
cp -p \$B/orig/ic_demo_runner.py /opt/abutron-ic-demo-trading/ic_demo_runner.py
for t in fp0512 fpdemos; do cp -p \$B/orig/\$t/research_os_entry.py \$LH/\$t/src/abutron/agent/; cp -p \$B/orig/\$t/native_agentic_sizing.py \$LH/\$t/src/abutron/execution/; done
cp -p \$B/orig/ic-demo-risk-limits-p55.env /etc/abutron/ic-demo-risk-limits-p55.env
rm -f \$D/abutron-ic-demo-9310.service.d/zz~~demo-sizer-$TS.conf \$D/abutron-ic-demo-9839.service.d/zz~~demo-sizer-$TS.conf \$D/abutron-ic-demo-9839.service.d/zz~~~ic9839-guard34-$TS.conf
for a in 0512 1622 1636 2582; do rm -f \$D/abutron-v9-production-fp-\$a.service.d/zz~~demo-sizer-$TS.conf; done
cp -p \$B/orig/ack-staged/*.conf $AB/new/; cp -p \$B/orig/ack-staged/SHA256SUMS $AB/SHA256SUMS
systemctl daemon-reload
echo "reverted demo-equity-sizer-$TS (sizing back to previous code; 9839 guard 19 %, publisher 9839 line 20 %; staged APPLY_B ACK copies back to the old ones)"
EOF
cat > $BK/MANIFEST <<EOF
demo-equity-sizer $TS (UTC). David t318u 19:04 SAST "automatic lot size per account equity" + t319u 19:08 SAST "use 9310 risk and cap". DEMO only.
changed:
  /opt/abutron-ic-demo-trading/ic_demo_runner.py (IC 9310/9839): ABUTRON_SIZER=1 -> lots = live equity x 2 % / loss per lot, floor step, clamp broker/EA max; min lot only if <= 7 % else HOLD SIZING_SIZER_MINLOT_*; replaces the old no-ceiling/10 % min-lot fallbacks while on
  /opt/abutron-demo-sizer-$TS/demo_sizer.py (new pure module)
  $LH/{fp0512,fpdemos}/src/abutron/agent/research_os_entry.py: ABUTRON_SIZER_RISK_PCT + limited_by in trade_cap info
  $LH/{fp0512,fpdemos}/src/abutron/execution/native_agentic_sizing.py: FP open-risk guard ABUTRON_FP_OPEN_RISK_GUARD_PCT (<=34) on top of NO_OWNER_AGG_CAP
  /etc/abutron/demo-sizer-$TS.env (6 runners), fp-demo-guard34-$TS.env (4 FP runners: guard 34, FP portfolio cap 34), ic-9839-owner-guard34-$TS.env (9839 runner guard 34)
  /etc/abutron/ic-demo-risk-limits-p55.env: publisher IC DEMO line map 9310=35,9839=35 (env only, publisher code unchanged)
  drop-ins zz~~demo-sizer-$TS.conf (6 runner units), zz~~~ic9839-guard34-$TS.conf (9839)
  staged APPLY_B ACK drop-ins in $AB/new now point to $T2 (rebuilt from the ACK scripts executed today; old copies predated fp-ack-ros + aggcap-off)
not changed: live units/trees, FP feed collector, publisher code, FP reconcile scripts, ACK scripts in use, CRM switches/ACK rows, positions, terminals, EAs
kill switches: ABUTRON_SIZER=0 in /etc/abutron/demo-sizer-$TS.env; ABUTRON_FP_OPEN_RISK_GUARD_PCT=0; ABUTRON_IC_OWNER_RISK_GUARD_PCT=0
revert: bash $BK/REVERT.sh
EOF
(cd $BK && find . -type f ! -name SHA256SUMS | sort | xargs sha256sum > SHA256SUMS)
echo "installed $(date -u +%T) UTC"
