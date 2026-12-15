#!/bin/bash
set -u
declare -A CID=([1636]=80cf848587fcec6311dd93560c1c46c6 [1622]=14eef404262094655b2040c8ced86a53 [2582]=6c396441ac5d4b76b2f1ffaf2951beb3)
SRC=/usr/local/lib/abutron-fp0512-vip
for a in 1636 1622 2582; do
  c=${CID[$a]}; B=$(ls -d /root/backups/fp$a-vip-*T185224Z); D=$B/new; mkdir -p $D
  iconv -f UTF-16 -t UTF-8 $SRC/AbutronFPVip0512.chart01.chr | sed "s/^InpConnectionId=35b81a287b6a030f2f46ff426b135e6c/InpConnectionId=$c/" | iconv -f UTF-8 -t UTF-16 > $D/AbutronFPVip$a.chart01.chr
  cp -a $SRC/AbutronFPVipCopierV1.ex5 $SRC/AbutronFPVipCopierV1.mq5 $D/
  echo "$a chr cid ok: $(iconv -f UTF-16 -t UTF-8 $D/AbutronFPVip$a.chart01.chr | grep -c "InpConnectionId=$c")  bom: $(head -c2 $D/AbutronFPVip$a.chart01.chr | xxd -p) vs $(head -c2 $SRC/AbutronFPVip0512.chart01.chr | xxd -p)"
  H=$(systemctl show abutron-client-mt5-$c.service -p ExecStart | grep -o '/opt/apex-client-mt5-handoff[^ ]*/worker_feed_v8_fp_handoff.py'); echo "  handoff: $H"
  cat >> $B/MANIFEST <<M
Staged (not active): new/AbutronFPVip$a.chart01.chr (VIP EA chart01 XAUUSD.r, InpConnectionId=this account), new/AbutronFPVipCopierV1.ex5/.mq5 (same build as 0512).
Remaining for the flat restart: handoff copy of $H with chart01 -> VIP chart + ex5 staging (same 4 edits as 0512's handoff), drop-in 96-fp$a-vip-<TS>.conf,
fp-restart go (flat guard), then copier/SMC: ACCOUNTS += $a (KIND=FP), copier+SMC ReadWritePaths += state dir, restart copier + SMC.
M
  (cd $B && find . -type f ! -name SHA256SUMS -exec sha256sum {} + > SHA256SUMS)
done
