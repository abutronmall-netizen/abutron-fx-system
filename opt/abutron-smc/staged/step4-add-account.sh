#!/bin/bash
# Add a CONVERTED FP demo (1636|1622|2582) to the Telegram copier + SMC bot (like 0512). Backup first; window-guarded restart of copier + SMC bot only (never a terminal).
set -u; export TZ=Africa/Johannesburg
A=${1:?acct}
declare -A CID=([1636]=80cf848587fcec6311dd93560c1c46c6 [1622]=14eef404262094655b2040c8ced86a53 [2582]=6c396441ac5d4b76b2f1ffaf2951beb3)
C=${CID[$A]:?bad acct}; BK=$(ls -d /root/backups/fp$A-vip-*T185224Z | head -1); FILES=/var/lib/private/abutron-client-mt5-$C/terminal/MQL5/Files
m=$((10#$(date +%M))); h=$((10#$(date +%H)))
blk() { local m=$1; (( m>=55 || m<=5 )) && return 0; (( m>=13 && m<=17 )) && return 0; (( m>=43 && m<=47 )) && return 0; return 1; }
for i in 0 1 2 3; do blk $(( (m+i)%60 )) && { echo "WINDOW-GUARD blocked (minute $m)"; exit 2; }; done
{ (( h==22 && m>=50 )) || (( h==23 && m<=5 )); } && { echo "WINDOW-GUARD 22:50-23:05"; exit 2; }
iconv -f UTF-16 -t UTF-8 /var/lib/private/abutron-client-mt5-$C/terminal/MQL5/Profiles/Charts/Default/chart01.chr | grep -q '^name=AbutronFPVipCopierV1' || { echo "ABORT: VIP EA not on chart01"; exit 3; }
age=$(( $(date +%s) - $(stat -c %Y $FILES/ABXVP_STATE_V1.txt) )); [ $age -lt 20 ] && grep -q '^VERSION.FP1.01' $FILES/ABXVP_STATE_V1.txt || { echo "ABORT: ABXVP_STATE not fresh/valid (age $age)"; exit 3; }
grep -q "^ACCT_${A}_CID=" /etc/abutron/tg-copier.env && { echo "already configured"; exit 0; }
D=$BK/copier-add; mkdir -p $D; chmod 700 $D
cp -a /etc/abutron/tg-copier.env /etc/abutron/smc-bot.env $D/
cat > $D/REVERT.sh <<R
#!/bin/bash
# remove FP $A from the copier + SMC bot (restores env files + drop-ins as before this step); restarts copier + SMC bot only (mind the windows)
install -m 0600 -o root -g root $D/tg-copier.env /etc/abutron/tg-copier.env; install -m 0600 -o root -g root $D/smc-bot.env /etc/abutron/smc-bot.env
rm -f /etc/systemd/system/abutron-tg-copier.service.d/zz-zz-fp-vip-$A.conf /etc/systemd/system/abutron-smc-bot.service.d/zz-fp-vip-$A.conf
systemctl daemon-reload; systemctl restart abutron-tg-copier.service; sleep 3; systemctl restart abutron-smc-bot.service
R
chmod 700 $D/REVERT.sh
python3 - "$A" "$C" <<'P'
import sys, re
a, c = sys.argv[1:3]
p = "/etc/abutron/tg-copier.env"; s = open(p).read()
s = re.sub(r"(?m)^ACCOUNTS=(.*)$", lambda m: "ACCOUNTS=" + m.group(1).rstrip() + "," + a, s, count=1)
s += "# David 8 Dec 2026 21:53 SAST: FP DEMO %s V9 -> VIP copier EA (open V9 positions left open)\nACCT_%s_CID=%s\nACCT_%s_KIND=FP\nACCT_%s_LOT=0.02\nACCT_%s_MAGIC=<num>\n" % (a, a, c, a, a, a)
open(p, "w").write(s)
p = "/etc/abutron/smc-bot.env"; s = open(p).read()
s = re.sub(r"(?m)^SMC_ACCOUNTS=(.*)$", lambda m: "SMC_ACCOUNTS=" + m.group(1).rstrip() + "," + a, s, count=1); open(p, "w").write(s)
P
mkdir -p /etc/systemd/system/abutron-smc-bot.service.d
printf '[Service]\n# FP DEMO %s VIP copier state dir (never wiped by workers). REVERT: %s/REVERT.sh\nReadWritePaths=-/var/lib/private/abutron-client-mt5-%s\n' $A $D $C > /etc/systemd/system/abutron-tg-copier.service.d/zz-zz-fp-vip-$A.conf
cp /etc/systemd/system/abutron-tg-copier.service.d/zz-zz-fp-vip-$A.conf /etc/systemd/system/abutron-smc-bot.service.d/zz-fp-vip-$A.conf
(cd $BK && find . -type f ! -name SHA256SUMS -exec sha256sum {} + > SHA256SUMS)
systemctl daemon-reload; systemctl restart abutron-tg-copier.service; echo "copier restarted $(date +%H:%M:%S) SAST"; sleep 12
systemctl restart abutron-smc-bot.service; echo "smc restarted $(date +%H:%M:%S) SAST"; sleep 15
systemctl is-active abutron-tg-copier abutron-smc-bot
python3 - "$A" <<'P'
import json, sys
a = sys.argv[1]; s = json.load(open('/var/lib/abutron-tg/status.json')); v = s["accounts"].get(a)
print("status t", s["t"], "| smc accounts", s.get("smc", {}).get("accounts"), "| min_lot_floor", s.get("min_lot_floor"))
print(a, "in status:", v is not None, {k: (v or {}).get(k) for k in ("equity", "positions", "orders", "enabled", "kill_file", "ea_version", "error")})
P
