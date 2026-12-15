"""Research Cycle BOUNCE-BUY plan writer (DEMO only). David pt637u/pt638u + parent steering 11 Dec 2026: strategy A (sweep + M5 CHoCH bounce, BUY only,
market entry, NO H4 filter, target = top of the 24h range, min 1.5R) as a real strategy on the IC demo runners 9839 and 9310.
Same mechanism as lineup_signals.py: evaluates the in_demo family 'bounce_buy' on CLOSED M5 bars and writes strategy-plans-bounce.json. No orders, no broker access.
Rules: pullback_fvg.scan_a(tp='rng'). Plan = market entry at the live ask while the signal is <= 15 min old and the ask has not run > 0.5 stop-distance from the signal close;
stop under the sweep low and target at the 24h high stay at the structural levels.
Kill switch: RC_BOUNCE_BUY=0 in the writer env (/etc/abutron/rc-pullback-fvg.env) -> no plans; or remove the id from ABUTRON_RC_ALLOW_IDS."""
from __future__ import annotations
import json, os, sys, time
sys.path.insert(0, "/opt/abutron-research-cycle/vendor"); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
import engine as E
import lineup_signals as LS
import pullback_fvg as PF

STATE = LS.STATE; BROKER = LS.BROKER
OUT = os.environ.get("RC_BOUNCE_OUT", os.path.join(STATE, "strategy-plans-bounce.json"))
LEDGER = os.environ.get("RC_BOUNCE_LEDGER", os.path.join(STATE, "strategy-plans-bounce-ledger.jsonl"))
MAX_SIGNAL_AGE = int(os.environ.get("RC_BOUNCE_MAX_SIGNAL_AGE_S", "900"))
LOOKBACK_DAYS = int(os.environ.get("RC_BOUNCE_LOOKBACK_DAYS", "25"))
FORCE = {PF.A_ID: {"id": PF.A_ID, "family": PF.A_FAMILY, "symbol": "XAUUSD", "params": PF.A_PARAMS}}

def enabled(): return os.environ.get("RC_BOUNCE_BUY", "1").strip() != "0"
def iso(t): return LS.iso(t)

def build_plan(sig, ask, now, sid, confidence=None):
    """Plan for one A signal (market entry at the ask), or (None, reason)."""
    L, Tg, e = sig["L"], sig["T"], sig["e"]; d_sig = e - L
    if now < sig["tc"] or now - sig["tc"] > MAX_SIGNAL_AGE: return None, "SIGNAL_AGE_%ds" % int(now - sig["tc"])
    if sig["outcome"] is not None: return None, "SIGNAL_ALREADY_RESOLVED_" + sig["outcome"]
    if ask <= L: return None, "PRICE_AT_OR_BELOW_STOP"
    if abs(ask - e) > 0.5 * d_sig: return None, "PRICE_MOVED_%.2fR_FROM_SIGNAL" % (abs(ask - e) / d_sig)
    d = ask - L
    if Tg - ask < 1.0 * d: return None, "TARGET_TOO_CLOSE"
    if E.cost_price("XAUUSD", int(now), ask) >= 0.5 * d: return None, "COST_TOO_HIGH_FOR_STOP"
    tc = sig["tc"]; R = round((Tg - ask) / d, 3)
    plan = {"direction": "BUY", "status": "PLAN", "confidence": confidence, "entry": round(ask, 3),
            "entry_zone": {"market": round(ask, 3), "pullback": round(ask - 0.25 * d, 3)},
            "stop": round(L, 3), "target": round(Tg, 3), "stop_distance": round(d, 3), "r_multiple": R, "rr": R,
            "episode_id": "rc:bounce:%s|%s|%d|BUY" % (sid, BROKER, tc), "source": "research_cycle:" + sid, "strategy_id": sid,
            "signal_bar_close_utc": iso(tc), "signal_tf": "M5", "created_at": iso(now),
            "reasons": ["RESEARCH_CYCLE_BOUNCE_BUY", "CLOSED_M5_BAR", "SWEEP_24H_LOW_CHOCH_DISCOUNT"],
            "rc_entry": {"mode": "market", "signal_close": round(e, 3), "sweep_low": round(sig["sweep_low"], 3), "range_top_24h": round(sig["range_top"], 3),
                         "h4_filter": False, "approved": "David pt637u/pt638u 11 Dec 2026 (parent steering)"}}
    return plan, None

def main():
    now = time.time()
    prom = {}
    try: prom = json.load(open(os.path.join(STATE, "promoted.json")))
    except (OSError, ValueError): pass
    strats = [s for s in prom.get("strategies", []) if s.get("status") == "in_demo" and s.get("family") == PF.A_FAMILY]
    if os.environ.get("RC_BOUNCE_FORCE") == "1": strats = list(FORCE.values())
    off = not enabled()
    if off: strats = []
    out = {"schema": "abutron.research_cycle.plans.v1", "variant": "bounce_buy_m5", "generated_at": iso(now), "mode": "RESEARCH_ONLY",
           "execution_enabled": False, "orders_sent": 0, "demo_only": True, "promoted_cycle": prom.get("cycle_id"),
           "max_signal_age_s": MAX_SIGNAL_AGE, "strategies_in_demo": len(strats), "flag_RC_BOUNCE_BUY": "off" if off else "on", "brokers": []}
    rows, diag = [], {}
    if off: diag["_flag"] = "DISABLED_BY_FLAG_RC_BOUNCE_BUY_0"
    try: snap = LS.snapshot()
    except Exception as exc:  # noqa: BLE001
        snap = None; diag["_snapshot"] = "NO_DATA_" + type(exc).__name__
    LS.LOOKBACK_DAYS = LOOKBACK_DAYS
    for st in strats:
        sid, sym = st["id"], st["symbol"]
        try:
            if snap is None: diag[sid] = "NO_SNAPSHOT"; continue
            q = snap.quotes.get(sym)
            if q is None: diag[sid] = "NO_QUOTE"; continue
            t5, b5 = LS.m5_series(sym, snap, now)
            if len(t5) < 1200: diag[sid] = "WARMING_UP_M5_%d" % len(t5); continue
            if now - (t5[-1] + 300) > 900: diag[sid] = "STALE_M5_FEED_%ds" % int(now - (t5[-1] + 300)); continue
            sigs = PF.scan_a(t5, b5, "rng")
            fresh = [x for x in sigs if 0 <= now - x["tc"] <= MAX_SIGNAL_AGE]
            if not fresh: diag[sid] = "NO_SETUP_IN_LAST_%ds (signals_in_window=%d)" % (MAX_SIGNAL_AGE, len(sigs)); continue
            plan, why = build_plan(fresh[-1], float(q.ask), now, sid, st.get("confidence"))
            if plan is None: diag[sid] = why; continue
            rows.append({"symbol": sym, "plan": plan}); diag[sid] = "PLAN"
        except Exception as exc:  # noqa: BLE001
            diag[sid] = "ERROR_" + type(exc).__name__ + ":" + str(exc)[:60]
    out["brokers"].append({"broker": BROKER, "status": "OK" if snap is not None else "NO_DATA", "symbols": rows, "diagnostics": diag})
    seen = set()
    try:
        for line in open(LEDGER):
            try: j = json.loads(line); seen.add(j.get("strategy_id", "") + "|" + j.get("signal_bar_close_utc", ""))
            except ValueError: pass
    except OSError: pass
    try:
        with open(LEDGER, "a") as fh:
            for r in rows:
                k = r["plan"]["strategy_id"] + "|" + r["plan"]["signal_bar_close_utc"]
                if k not in seen: fh.write(json.dumps(dict(r["plan"], broker=BROKER, symbol=r["symbol"])) + "\n")
    except OSError: pass
    LS.wj(OUT, out)
    print(json.dumps({"bounce_signals": len(rows), "in_demo": len(strats), "diag": diag}))
    return 0

if __name__ == "__main__":
    sys.exit(main())
