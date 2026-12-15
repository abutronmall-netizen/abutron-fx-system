#!/bin/bash
# prep (no restart): attested VIP release dir + one handoff copy per account (shared V9 handoff + stage_vip_overlay)
set -eu
L=/usr/local/lib/abutron-fp-vip-demos; mkdir -p $L; chmod 755 $L
cp -a /usr/local/lib/abutron-fp0512-vip/AbutronFPVipCopierV1.ex5 /usr/local/lib/abutron-fp0512-vip/AbutronFPVipCopierV1.mq5 $L/
for a in 1636 1622 2582; do B=$(ls -d /root/backups/fp$a-vip-*T185224Z); cp -a $B/new/AbutronFPVip$a.chart01.chr $L/; done
chown -R root:root $L; chmod 644 $L/*
(cd $L && sha256sum AbutronFPVipCopierV1.ex5 AbutronFPVip*.chart01.chr > SHA256SUMS; cat SHA256SUMS | cut -c1-20)
SHARED=$(systemctl show abutron-client-mt5-80cf848587fcec6311dd93560c1c46c6.service -p ExecStart | grep -o '/opt/apex-client-mt5-handoff[^ ]*/worker_feed_v8_fp_handoff.py')
for a in 1636 1622 2582; do
  B=$(ls -d /root/backups/fp$a-vip-*T185224Z); TS=${B##*-}; H=/opt/apex-client-mt5-handoff-v117-trailoff-vip-$a-$TS
  mkdir -p $H; python3 /opt/abutron-smc/staged/make_handoff.py $SHARED $H/worker_feed_v8_fp_handoff.py; chmod 755 $H; chmod 644 $H/worker_feed_v8_fp_handoff.py
  python3 -m py_compile $H/worker_feed_v8_fp_handoff.py && rm -rf $H/__pycache__
  cp -a /opt/abutron-smc/staged/fp-conv.sh $B/fp-conv.sh; chmod 700 $B/fp-conv.sh
  echo "$a handoff ok: $(diff $SHARED $H/worker_feed_v8_fp_handoff.py | grep -c '^[<>]') changed lines; sha $(sha256sum $H/worker_feed_v8_fp_handoff.py | cut -c1-12)"
  (cd $B && find . -type f ! -name SHA256SUMS -exec sha256sum {} + > SHA256SUMS)
done
for a in 1636 1622 2582; do B=$(ls -d /root/backups/fp$a-vip-*T185224Z)
cat > $B/REVERT.sh <<R
#!/bin/bash
# FP DEMO $a revert to V9: removes the VIP drop-in, re-enables the V9 timer. RESTART=1 additionally restarts the worker so the V9 bridge EA returns (open positions stay open; window-guarded).
exec bash $B/fp-conv.sh $a revert
R
chmod 700 $B/REVERT.sh; (cd $B && find . -type f ! -name SHA256SUMS -exec sha256sum {} + > SHA256SUMS); done
echo prep-done
