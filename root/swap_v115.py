#!/usr/bin/env python3
"""Swap FP demo terminals to ApexNativeWriter v1.15 ONLY while flat.
Never closes/modifies positions, never touches CRM/ACK state. Polls each 60s up to DEADLINE_MIN."""
import hashlib, sqlite3, subprocess, sys, time, glob, os
from datetime import datetime
NEW = "71504af2d1f3c84ccb992f9de412e4ad783550d35afd3349f0c02427bbc6e5e7"
C = {"0512": "35b81a287b6a030f2f46ff426b135e6c", "1622": "14eef404262094655b2040c8ced86a53",
     "1636": "80cf848587fcec6311dd93560c1c46c6", "2582": "6c396441ac5d4b76b2f1ffaf2951beb3"}
HANDOFF = "/opt/apex-client-mt5-handoff-v115-20261127/worker_feed_v8_fp_handoff.py"
B = open("/root/.ea115_backup").read().strip()
DROP = """# 2026-11-27 (owner approved, David 11:09 CET): stage ApexNativeWriter v1.15 (planned-RR TP re-anchor)
# via a handoff copy identical to the original except the v1.15 release path/hash. Added only while flat.
# Rollback: bash %s/REVERT
[Service]
ExecStart=
ExecStart=/usr/bin/python3 -B %s
""" % (B, HANDOFF)
def now(): return datetime.now().strftime("%Y-%m-%d %H:%M:%S %Z")
def log(m): print(now(), m, flush=True)
def unit(c): return "abutron-client-mt5-%s.service" % c
def crm(c):
    db = sqlite3.connect("file:/var/lib/apex-signup/accounts.sqlite3?mode=ro", uri=True)
    try:
        st = db.execute("select status from apex_mt5_connections where id=?", (c,)).fetchone()[0]
        d, e = db.execute("select desired_enabled,effective_enabled from apex_trade_controls where connection_id=?", (c,)).fetchone()
        return st, int(d), int(e)
    finally: db.close()
def fdir(c): return "/var/lib/private/abutron-client-mt5-%s/terminal/MQL5/Files" % c
def ea_sha(c):
    try: return hashlib.sha256(open("/var/lib/private/abutron-client-mt5-%s/terminal/MQL5/Experts/ABUTRON/ApexNativeWriter.ex5" % c, "rb").read()).hexdigest()
    except OSError: return None
def flat(c):
    sr = glob.glob(fdir(c) + "/ABUTRON_FP_POSITION_STOP_RISK_V1_*.txt")
    hs = glob.glob(fdir(c) + "/ABUTRON_FP_ACCOUNT_HISTORY_V101_*.txt")
    if not sr or not hs: return False, "no evidence files"
    s = open(sr[0], encoding="utf-8-sig").read().splitlines(); sa = time.time() - os.path.getmtime(sr[0])
    h = max(hs, key=os.path.getmtime); hl = open(h, encoding="utf-8-sig").read().splitlines(); ha = time.time() - os.path.getmtime(h)
    ok = s[6] == "0" and s[7] == "0" and hl[14] == "0" and hl[15] == "0" and sa < 30 and ha < 120
    return ok, "sr=%s/%s age=%.0fs hist=%s/%s age=%.0fs" % (s[6], s[7], sa, hl[14], hl[15], ha)
def execstart(c):
    return subprocess.run(["systemctl", "show", unit(c), "-p", "ExecStart", "--value"], capture_output=True, text=True).stdout
def swap(a):
    c = C[a]
    if ea_sha(c) == NEW: log("%s already on v1.15" % a); return True
    ok, why = flat(c); st, d, e = crm(c)
    if not ok or st != "CONNECTED":
        log("WAIT %s not swappable: flat=%s %s CRM=%s sw=(%d,%d)" % (a, ok, why, st, d, e)); return False
    dd = "/etc/systemd/system/%s.d" % unit(c); os.makedirs(dd, exist_ok=True)
    p = dd + "/90-ea-v115-20261127.conf"; open(p, "w").write(DROP)
    subprocess.run(["systemctl", "daemon-reload"], check=True)
    if HANDOFF not in execstart(c):
        os.remove(p); subprocess.run(["systemctl", "daemon-reload"])
        log("ABORT %s drop-in not honoured by transient unit; removed" % a); return False
    ok, why = flat(c)
    if not ok:
        log("WAIT %s became non-flat before restart (%s); drop-in stays (applies on next start)" % (a, why)); return False
    t0 = now()
    r = subprocess.run(["systemctl", "restart", unit(c)], capture_output=True, text=True, timeout=90)
    log("RESTART %s at %s rc=%s pre=(%s) CRM sw=(%d,%d)" % (a, t0, r.returncode, why, d, e))
    for i in range(60):
        time.sleep(5)
        try: st, d, e = crm(c)
        except Exception: st, d, e = "err", -1, -1
        sha = ea_sha(c)
        if i % 4 == 0: log("  wait %s i=%d CRM=%s sw=(%d,%d) ea=%s" % (a, i, st, d, e, (sha or "none")[:8]))
        if sha == NEW and st == "CONNECTED" and e == 1:
            log("SWAP_OK %s restart=%s CRM=%s sw=(%d,%d) ea=%s %s" % (a, t0, st, d, e, sha[:12], flat(c)[1])); return True
    log("SWAP_PENDING %s after 5 min: CRM=%s sw=(%d,%d) ea=%s" % (a, st, d, e, (ea_sha(c) or "none")[:8])); return True
if __name__ == "__main__":
    todo = sys.argv[1].split(",")
    deadline = time.time() + int(sys.argv[2]) * 60 if len(sys.argv) > 2 else time.time()
    while todo:
        for a in list(todo):
            if swap(a): todo.remove(a)
        if not todo or time.time() > deadline: break
        time.sleep(60)
    log("DONE remaining_not_swapped=%s" % ",".join(todo))
