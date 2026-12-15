#!/bin/bash
# step 3 (David 8 Dec 2026 21:53 SAST): FLOOR_MAX_RISK_PCT=0.10 for copier + SMC bot. Backup first, window-guarded restart.
set -u
m=$((10#$(date +%M))); h=$((10#$(TZ=Africa/Johannesburg date +%H)))
blk() { local m=$1; (( m>=55 || m<=5 )) && return 0; (( m>=13 && m<=17 )) && return 0; (( m>=43 && m<=47 )) && return 0; return 1; }
for i in 0 1 2 3; do blk $(( (m+i)%60 )) && { echo "WINDOW-GUARD blocked (minute $m)"; exit 2; }; done
(( h==22 && m>=50 )) || (( h==23 && m<=5 )) && { echo "WINDOW-GUARD 22:50-23:05"; exit 2; }
S=/opt/abutron-smc/staged
[ -f $S/copier.v2.py ] && [ -f $S/smc_bot.v2.py ] || { echo "missing staged v2"; exit 3; }
cmp -s /opt/abutron-tg/copier.py $S/copier.py || { echo "ABORT: live copier.py is not the v1 staged patch"; exit 3; }
TS=$(date -u +%Y%m%dT%H%M%SZ); B=/root/backups/smc-bot-floorcap-$TS; mkdir -p $B/files; chmod 700 $B
cp -a /opt/abutron-tg/copier.py $B/files/copier.py; cp -a /opt/abutron-smc/smc_bot.py $B/files/smc_bot.py
cp -a /etc/abutron/tg-copier.env $B/files/tg-copier.env; cp -a /var/lib/abutron-tg/status.json $B/files/status.json
cat > $B/REVERT.sh <<R
#!/bin/bash
# REVERT FLOOR_MAX_RISK_PCT: restore copier.py, smc_bot.py, tg-copier.env as before 21:53 SAST change; restart copier + SMC bot (mind the no-restart windows)
set -e
install -m 0755 -o root -g root $B/files/copier.py /opt/abutron-tg/copier.py
install -m 0755 -o root -g root $B/files/smc_bot.py /opt/abutron-smc/smc_bot.py
install -m 0600 -o root -g root $B/files/tg-copier.env /etc/abutron/tg-copier.env
systemctl restart abutron-tg-copier.service; sleep 3; systemctl restart abutron-smc-bot.service; sleep 5
systemctl is-active abutron-tg-copier abutron-smc-bot
R
chmod 700 $B/REVERT.sh
cat > $B/MANIFEST <<M
smc-bot-floorcap $TS (UTC). David 8 Dec 2026 21:53 SAST: any min-lot-floor 0.01 trade (copier or SMC bot) whose SL risk > FLOOR_MAX_RISK_PCT (0.10) of equity is skipped, logged floor_skipped + floor_skip_reason.
Changed: /opt/abutron-tg/copier.py (calc_lot + SKIP_FLOOR_MAX_RISK), /opt/abutron-smc/smc_bot.py (size() + SMC_FLOOR_SKIPPED log), /etc/abutron/tg-copier.env (+FLOOR_MAX_RISK_PCT=0.10, read by both units).
REVERT: bash $B/REVERT.sh
M
(cd $B && find . -type f ! -name SHA256SUMS -exec sha256sum {} + > SHA256SUMS)
install -m 0755 -o root -g root $S/copier.v2.py /opt/abutron-tg/copier.py
install -m 0755 -o root -g root $S/smc_bot.v2.py /opt/abutron-smc/smc_bot.py
grep -q '^FLOOR_MAX_RISK_PCT=' /etc/abutron/tg-copier.env || printf '# David 8 Dec 2026 21:53 SAST: min-lot-floor trades risking more than this fraction of equity are skipped (floor_skipped)\nFLOOR_MAX_RISK_PCT=0.10\n' >> /etc/abutron/tg-copier.env
/opt/abutron-tg/venv/bin/python -c "import ast;ast.parse(open('/opt/abutron-tg/copier.py').read());ast.parse(open('/opt/abutron-smc/smc_bot.py').read())" || { echo "SYNTAX FAIL -> reverting"; bash $B/REVERT.sh; exit 4; }
systemctl restart abutron-tg-copier.service; echo "copier restarted $(TZ=Africa/Johannesburg date +%H:%M:%S) SAST"; sleep 8
systemctl restart abutron-smc-bot.service; echo "smc restarted $(TZ=Africa/Johannesburg date +%H:%M:%S) SAST"; sleep 15
systemctl is-active abutron-tg-copier abutron-smc-bot
python3 - <<'P'
import json; s=json.load(open('/var/lib/abutron-tg/status.json')); q=s.get('smc',{})
print("status t", s["t"], "floor", s.get("min_lot_floor"), "smc t", q.get("t"), "log_only", q.get("log_only"), "floor_max", q.get("floor_max_risk_pct"), "err", q.get("error"))
for a, v in s["accounts"].items(): print(a, v.get("equity"), "pos", v.get("positions"), "ord", v.get("orders"), v.get("error"))
P
echo BACKUP=$B
