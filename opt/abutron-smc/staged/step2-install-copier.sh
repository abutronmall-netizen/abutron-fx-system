#!/bin/bash
# step 2: install patched copier (MIN_LOT_FLOOR + smc status merge), MIN_LOT_FLOOR=1 in tg-copier.env, restart copier (window-guarded)
set -u
B=/root/backups/smc-bot-20261208T184854Z
m=$((10#$(date +%M))); h=$((10#$(TZ=Africa/Johannesburg date +%H)))
blk() { local m=$1; (( m>=55 || m<=5 )) && return 0; (( m>=13 && m<=17 )) && return 0; (( m>=43 && m<=47 )) && return 0; return 1; }
for i in 0 1 2 3; do blk $(( (m+i)%60 )) && { echo "WINDOW-GUARD blocked (minute $m)"; exit 2; }; done
(( h==22 && m>=50 )) || (( h==23 && m<=5 )) && { echo "WINDOW-GUARD 22:50-23:05"; exit 2; }
cmp -s /opt/abutron-tg/copier.py $B/files/opt/abutron-tg/copier.py || { echo "ABORT: live copier.py changed since backup"; exit 3; }
install -m 0755 -o root -g root /opt/abutron-smc/staged/copier.py /opt/abutron-tg/copier.py
grep -q '^MIN_LOT_FLOOR=' /etc/abutron/tg-copier.env || printf '# David 8 Dec 2026 20:29 SAST: one 0.01 leg at TP1 when the 2%% cap / risk sizing would skip (margin permitting)\nMIN_LOT_FLOOR=1\n' >> /etc/abutron/tg-copier.env
systemctl restart abutron-tg-copier.service; echo "copier restarted $(TZ=Africa/Johannesburg date +%H:%M:%S) SAST"
sleep 25; systemctl is-active abutron-tg-copier.service
journalctl -u abutron-tg-copier --since '-40 s' --no-pager | grep -v -i -E 'TELEGRAM|api_hash|phone' | tail -6 | cut -c1-200
python3 - <<'P'
import json; s=json.load(open('/var/lib/abutron-tg/status.json'))
print("status t", s["t"], "min_lot_floor", s.get("min_lot_floor"), "smc merged:", "enabled" in s.get("smc", {}), "log_only", s.get("smc", {}).get("log_only"))
for a, v in s["accounts"].items(): print(a, {k: v.get(k) for k in ("equity", "positions", "orders", "enabled", "kill_file", "exposure", "error")})
P
