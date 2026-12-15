set -e
TS=$(date -u +%Y%m%dT%H%M%SZ); B=/root/backups/tg-vip-copier-lot002-$TS; mkdir -p $B/orig $B/new; chmod 700 $B; echo $B > /root/backups/.last-tg-lot002
P=$(cat /root/backups/.last-tg-vip-copier)
TPL=/opt/abutron/client-mt5-template-ic/MQL5/Experts/ABUTRON/AbutronICDemoTraderV1.ex5; SRC=/opt/abutron-ic-demo-trading/mql5
cp -p $TPL $B/orig/template-AbutronICDemoTraderV1.ex5; cp -p $SRC/AbutronICDemoTraderV1.ex5 $B/orig/src-AbutronICDemoTraderV1.ex5; cp -p $SRC/AbutronICDemoTraderV1.mq5 $B/orig/src-AbutronICDemoTraderV1.mq5
cp -p /etc/abutron/tg-copier.env $B/orig/tg-copier.env; cp -p /opt/abutron-tg/copier.py /opt/abutron-tg/tgparse.py $B/orig/; cp -p /etc/systemd/system/abutron-tg-copier.service $B/orig/
cp -p /var/lib/abutron-tg/copier_state.json $B/orig/
cp -p /var/tmp/vp106/AbutronICDemoTraderV1.ex5 /var/tmp/vp106/AbutronICDemoTraderV1.mq5 /var/tmp/vp106/AbutronICDemoTraderV1.compile.log $B/new/
for C in 76baf42396b16a12b3887a0b004886d6 6cf75abcce*; do F=/var/lib/private/abutron-client-mt5-$C/terminal/MQL5/Files; grep -E '^(VERSION|ORD|POS)' $F/ABXVP_STATE_V1.txt > $B/pre-vip-${C:0:4}.txt; grep -E '^POS' $F/ABXIC_TRADE_ACCOUNT_V1.txt > $B/pre-allpos-${C:0:4}.txt; done
NEWSHA=$(sha256sum $B/new/AbutronICDemoTraderV1.ex5 | cut -d' ' -f1); OLDSHA=$(sha256sum $TPL | cut -d' ' -f1)
sed -e "s#^B=.*#B=$B#" -e "s#^NEWSHA=.*#NEWSHA=$NEWSHA#" -e "s#^OLDSHA=.*#OLDSHA=$OLDSHA#" -e 's#for EA v1.05 (VIP copier channel)#for EA v1.06 (VIP max lot 0.02)#' $P/vip-restart.sh > $B/ic-restart-v106.sh; chmod 700 $B/ic-restart-v106.sh
sed 's/^LOT=.*/LOT=0.02/' /etc/abutron/tg-copier.env > $B/new/tg-copier.env; chmod 600 $B/new/tg-copier.env
cat > $B/MANIFEST <<E1
tg-vip-copier-lot002 (David 8 Dec 2026 14:25 "increase the lot size to 0.02", 14:30 "do all now"; IC DEMO 9839+9310 only).
1. EA AbutronICDemoTraderV1 v1.05 (3e9be620) -> v1.06 (${NEWSHA:0:8}): VP_MAXLOT 0.01 -> 0.02, state VERSION label 1.06. Nothing else changed.
   Template-ic + shared src swapped; terminals restarted with ic-restart-v106.sh (copy of /root/ic-restart.sh logic: window guard, stop + systemd-run, positions-identical check).
2. /etc/abutron/tg-copier.env LOT=0.01 -> 0.02; abutron-tg-copier.service restarted.
Pre-restart VIP orders/positions: pre-vip-*.txt; all positions: pre-allpos-*.txt.
REVERT: bash REVERT.sh (restores env LOT=0.01 + copier restart; EA rollback needs a terminal restart, see REVERT.sh).
E1
cat > $B/REVERT.sh <<E2
#!/bin/bash
# REVERT lot 0.02 -> 0.01. Never touches positions.
install -m 600 -o root -g root $B/orig/tg-copier.env /etc/abutron/tg-copier.env
systemctl restart abutron-tg-copier.service
echo "copier back to LOT=0.01. EA v1.06 accepts 0.01 too (no EA rollback needed). Full EA rollback to v1.05: install $B/orig/template-AbutronICDemoTraderV1.ex5 over template+src ex5 and $B/orig/src-AbutronICDemoTraderV1.mq5 over src mq5, then stop + systemd-run each IC terminal."
E2
chmod 700 $B/REVERT.sh
cd $B && find . -type f ! -name SHA256SUMS -exec sha256sum {} + > SHA256SUMS
echo $B; cat $B/pre-vip-*.txt | sed -E 's/\b[0-9]{6}([0-9]{4})\b/******\1/g'
