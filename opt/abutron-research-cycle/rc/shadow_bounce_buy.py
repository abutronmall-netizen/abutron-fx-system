"""LOG-ONLY shadow: strategy A 'bounce buy' (sweep of the 24h low + M5 CHoCH, BUY only, market entry, NO H4 filter), David pt638u 11 Dec 2026.
Writes signals and simulated outcomes to /var/lib/abutron-research-cycle/shadow_bounce_buy.jsonl. Places NO orders, publishes NO plan file, is on NO allow-list
(its ids bounce_buy_A_3R / bounce_buy_A_rng are not in promoted.json, so no runner could ever read them). Two variants: target 3R and target 24h range top (min 1.5R).
Records: {"type":"signal"...} when a signal fires, {"type":"outcome"...} once SL/TP/5-day exit is reached on closed bars (simulated, costs included).
Kill switch: RC_SHADOW_BOUNCE=0 in the writer env (/etc/abutron/rc-pullback-fvg.env)."""
from __future__ import annotations
import json, os, sys, time
sys.path.insert(0, "/opt/abutron-research-cycle/vendor"); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
import lineup_signals as LS
import pullback_fvg as PF

STATE = LS.STATE
OUT = os.environ.get("RC_SHADOW_BOUNCE_OUT", os.path.join(STATE, "shadow_bounce_buy.jsonl"))
LOOKBACK_DAYS = int(os.environ.get("RC_SHADOW_LOOKBACK_DAYS", "25"))
VARIANTS = ("3R", "rng")
def enabled(): return os.environ.get("RC_SHADOW_BOUNCE", "1").strip() != "0"
def iso(t): return LS.iso(t)

def read_keys(path):
    sig, out = set(), set()
    try:
        for line in open(path):
            try: j = json.loads(line)
            except ValueError: continue
            (sig if j.get("type") == "signal" else out).add(j.get("key"))
    except OSError: pass
    return sig, out

def records(trades, t5, now, seen_sig, seen_out, variant):
    """new jsonl records for the scan result of one variant."""
    new = []
    for x in trades:
        key = "%s|%s" % (variant, iso(x["tc"]))
        if key not in seen_sig:
            new.append({"type": "signal", "key": key, "variant": variant, "strategy": "bounce_buy_A", "symbol": "XAUUSD", "direction": "BUY",
                        "signal_bar_close_utc": iso(x["tc"]), "entry": round(x["e"], 3), "stop": round(x["L"], 3), "target": round(x["T"], 3),
                        "stop_distance": round(x["d"], 3), "rr": round((x["T"] - x["e"]) / x["d"], 2), "sweep_low": round(x["sweep_low"], 3),
                        "range_top_24h": round(x["range_top"], 3), "logged_utc": iso(now), "backfill": bool(now - x["tc"] > 600),
                        "shadow": True, "orders": 0})
        if x["outcome"] is not None and key not in seen_out:
            new.append({"type": "outcome", "key": key, "variant": variant, "outcome": x["outcome"], "r_net": round(x["R"], 3),
                        "exit_bar_utc": iso(t5[x["kx"]]), "bars_held": x["kx"] - x["k0"], "logged_utc": iso(now), "shadow": True, "orders": 0})
    return new

def main():
    now = time.time()
    if not enabled(): print(json.dumps({"shadow_bounce": "DISABLED_BY_FLAG_RC_SHADOW_BOUNCE_0"})); return 0
    try: snap = LS.snapshot()
    except Exception as exc:  # noqa: BLE001
        snap = None; print("snapshot", type(exc).__name__)
    LS.LOOKBACK_DAYS = LOOKBACK_DAYS
    t5, b5 = LS.m5_series("XAUUSD", snap, now)
    if len(t5) < 1200: print(json.dumps({"shadow_bounce": "WARMING_UP_M5_%d" % len(t5)})); return 0
    if now - (t5[-1] + 300) > 900: print(json.dumps({"shadow_bounce": "STALE_M5_FEED_%ds" % int(now - (t5[-1] + 300))})); return 0
    seen_sig, seen_out = read_keys(OUT)
    new = []
    for v in VARIANTS: new += records(PF.scan_a(t5, b5, v), t5, now, seen_sig, seen_out, v)
    if new:
        with open(OUT, "a") as fh:
            for r in new: fh.write(json.dumps(r) + "\n")
    print(json.dumps({"shadow_bounce_new_records": len(new), "signals_total": len(seen_sig) + sum(1 for r in new if r["type"] == "signal"), "file": OUT}))
    return 0

if __name__ == "__main__":
    sys.exit(main())
