#!/bin/bash
# stage backup + new files for the TG VIP copier. Changes nothing live.
set -e
TS=$(date -u +%Y%m%dT%H%M%SZ); B=/root/backups/tg-vip-copier-$TS; mkdir -p $B/orig $B/new; chmod 700 $B; echo $B > /root/backups/.last-tg-vip-copier
C39=$(grep '^CN_CID=' /etc/abutron/callisto-9839.env | cut -d= -f2); C10=$(grep '^CN_CID=' /etc/abutron/callisto-9310.env | cut -d= -f2)
[ ${#C39} = 32 ] && [ ${#C10} = 32 ]
TPL=/opt/abutron/client-mt5-template-ic/MQL5/Experts/ABUTRON/AbutronICDemoTraderV1.ex5; SRC=/opt/abutron-ic-demo-trading/mql5
cp -p $TPL $B/orig/template-AbutronICDemoTraderV1.ex5; cp -p $SRC/AbutronICDemoTraderV1.ex5 $B/orig/src-AbutronICDemoTraderV1.ex5; cp -p $SRC/AbutronICDemoTraderV1.mq5 $B/orig/src-AbutronICDemoTraderV1.mq5
cp -p /opt/abutron-callisto-9839/cn_runner.py $B/orig/cn_runner-9839.py; cp -p /opt/abutron-callisto-9310/cn_runner.py $B/orig/cn_runner-9310.py
ls -la /etc/systemd/system/abutron-ic-demo-9839.service.d /etc/systemd/system/abutron-ic-demo-9310.service.d > $B/orig/dropins-listing.txt
cp -a /opt/abutron-tg $B/orig/opt-abutron-tg-listing 2>/dev/null || true; rm -rf $B/orig/opt-abutron-tg-listing; ls -la /opt/abutron-tg > $B/orig/opt-abutron-tg-listing.txt
cp -p /var/tmp/vp105/AbutronICDemoTraderV1.ex5 /var/tmp/vp105/AbutronICDemoTraderV1.mq5 /var/tmp/vp105/AbutronICDemoTraderV1.compile.log $B/new/
cp /var/tmp/tgstage/* $B/new/
sed -i "s/__CID9310__/$C10/" $B/new/abutron-tg-copier.service
grep -q "$C39" $B/new/abutron-tg-copier.service || { echo "9839 CID mismatch in unit"; exit 2; }
umask 077; cat > $B/new/tg-copier.env <<E2
# TG VIP copier config (David 8 Dec 2026 12:22 SAST). DEMO accounts only. PLACE_ORDERS=0 => logs signals only.
PLACE_ORDERS=1
ACCOUNTS=9839,9310
ACCT_9839_CID=$C39
ACCT_9310_CID=$C10
VP_MAGIC=<num>
LOT=0.01
MAX_PER_ACCT=9
PEND_SEC=14400
DEDUP_SEC=7200
E2
NEWSHA=$(sha256sum $B/new/AbutronICDemoTraderV1.ex5 | cut -d' ' -f1); OLDSHA=$(sha256sum $TPL | cut -d' ' -f1)
P=$(cat /root/backups/.last-callisto-9310)
sed -e "s#^B=.*#B=$B#" -e "s#^NEWSHA=.*#NEWSHA=$NEWSHA#" -e "s#^OLDSHA=.*#OLDSHA=$OLDSHA#" \
    -e 's#for EA v1.04 (CN signal exits)#for EA v1.05 (VIP copier channel)#' -e 's#rollback disabled for 9310.*esac#XX#' $P/cn-restart.sh > $B/vip-restart.sh
chmod 700 $B/vip-restart.sh
grep -c "$NEWSHA" $B/vip-restart.sh
cat > $B/REVERT.sh <<E3
#!/bin/bash
# REVERT TG VIP copier. Never closes positions: VIP positions keep their broker SL/TP (or close them by hand in MT5 if wanted).
touch /etc/abutron/tg-copier-9839.kill /etc/abutron/tg-copier-9310.kill; sleep 8      # EA cancels VIP pendings, rejects new VIP requests
systemctl disable --now abutron-tg-copier.service 2>/dev/null
rm -f /etc/systemd/system/abutron-tg-copier.service
rm -f /etc/systemd/system/abutron-ic-demo-9839.service.d/zz-tg-vip-ignore-magic.conf /etc/systemd/system/abutron-ic-demo-9310.service.d/zz-tg-vip-ignore-magic.conf
rm -f /etc/systemd/system/abutron-callisto-9839.service.d/zz-tg-vip-risk-ignore.conf /etc/systemd/system/abutron-callisto-9310.service.d/zz-tg-vip-risk-ignore.conf
install -m 644 -o root -g root $B/orig/cn_runner-9839.py /opt/abutron-callisto-9839/cn_runner.py
install -m 644 -o root -g root $B/orig/cn_runner-9310.py /opt/abutron-callisto-9310/cn_runner.py
systemctl daemon-reload
for C in $C39 $C10; do rm -f /var/lib/private/abutron-client-mt5-\$C/terminal/MQL5/Files/ABXVP_ENABLE_V1.txt; done
echo "VIP copier removed. EA v1.05 stays loaded (VIP channel inert without ABXVP_ENABLE_V1.txt). To also roll the EA back to v1.04:"
echo "  install $B/orig/template-AbutronICDemoTraderV1.ex5 over the template + src, then stop + systemd-run relaunch each IC terminal (no positions touched)."
echo "State kept in /var/lib/abutron-tg."
E3
chmod 700 $B/REVERT.sh
echo staged $B
