#!/usr/bin/env python3
"""ABUTRON cent-account balance status writer (David Walker 10 Dec 2026 22:35 SAST: show cent accounts like the terminal does,
e.g. Balance 66.08 USC, never converted to USD). Root, read-only on terminal files. Per account, the currency comes from the
terminal's own export (ACCOUNT_CURRENCY); only CENT currencies are published. Non-cent accounts (EUR/USD) are never written."""
import json, os, re, time
from pathlib import Path
OUT = Path("/var/lib/abutron-account-status"); BASE = Path("/var/lib/private")
SRC = ("ABXVP_STATE_V1.txt", "ABUTRON_JM_ACCOUNT_V1.txt")
CENT = {"USC", "EUC", "GBC", "JPC"}
def is_cent(cur): c = (cur or "").strip().upper(); return c in CENT or "CENT" in c
def kv(p):
    d = {}
    for ln in p.read_text(errors="replace").replace("\r", "").split("\n"):
        x = ln.split("\t")
        if len(x) == 2: d[x[0]] = x[1]
    return d
def once():
    OUT.mkdir(mode=0o755, exist_ok=True); seen = set()
    for d in BASE.glob("abutron-client-mt5-*"):
        cid = d.name.rsplit("-", 1)[-1]
        if not re.fullmatch(r"[0-9a-f]{32}", cid): continue
        F = d / "terminal" / "MQL5" / "Files"; best = None
        for n in SRC:
            p = F / n
            try:
                st = p.stat(); v = kv(p)
            except OSError: continue
            if v.get("CURRENCY") and v.get("BALANCE") and (best is None or st.st_mtime > best[0]): best = (st.st_mtime, v, n)
        if not best or not is_cent(best[1]["CURRENCY"]): continue
        mt, v, n = best
        try: bal = float(v["BALANCE"]); eq = float(v.get("EQUITY", v["BALANCE"]))
        except ValueError: continue
        rec = dict(connection_id=cid, currency=v["CURRENCY"].strip().upper(), cent=True, balance=round(bal, 2), equity=round(eq, 2),
                   floating=round(eq - bal, 2), source=n, observed_at=int(mt), written_at=int(time.time()))
        tmp = OUT / (cid + ".tmp"); tmp.write_text(json.dumps(rec)); os.chmod(tmp, 0o644); os.replace(tmp, OUT / (cid + ".json")); seen.add(cid)
    for p in OUT.glob("*.json"):
        if p.stem not in seen and time.time() - p.stat().st_mtime > 3600: p.unlink()
if __name__ == "__main__":
    while True:
        try: once()
        except Exception as ex: print("status writer error", type(ex).__name__, str(ex)[:150], flush=True)
        time.sleep(10)
