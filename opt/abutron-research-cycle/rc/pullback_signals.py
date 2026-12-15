"""Research Cycle PULLBACK-FVG BUY plan writer (DEMO only). David pt637u/pt638u 11 Dec 2026: strategy B (pullback_fvg_buy) on the IC demo runners 9839 and 9310.
Same mechanism as lineup_signals.py: evaluates the in_demo family 'pullback_fvg_buy' on CLOSED M5/M15 bars and writes strategy-plans-pullback.json
(same shape/checks as strategy-plans-lineup.json): plan file -> pullback limit (rc_limit) -> demo runner. No orders, no broker access.
Rules: see pullback_fvg.py (M15 BOS -> buy limit at the bullish FVG midpoint, stop under the impulse low, 3R, H4 trend not down, limit valid 2 h).
Kill switch: RC_PULLBACK_FVG=0 in the writer env (/etc/abutron/rc-pullback-fvg.env) -> no plans published; or remove the id from ABUTRON_RC_ALLOW_IDS."""
from __future__ import annotations
import json, os, sys, time
sys.path.insert(0, "/opt/abutron-research-cycle/vendor"); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
import engine as E
import ros_fixes as FX
import lineup_signals as LS
import pullback_fvg as PF

STATE = LS.STATE; BROKER = LS.BROKER
OUT = os.environ.get("RC_PULLBACK_OUT", os.path.join(STATE, "strategy-plans-pullback.json"))
LEDGER = os.environ.get("RC_PULLBACK_LEDGER", os.path.join(STATE, "strategy-plans-pullback-ledger.jsonl"))
MAX_SIGNAL_AGE = int(os.environ.get("RC_PULLBACK_MAX_SIGNAL_AGE_S", "900"))
LOOKBACK_DAYS = int(os.environ.get("RC_PULLBACK_LOOKBACK_DAYS", "25"))
FORCE = {PF.B_ID: {"id": PF.B_ID, "family": PF.B_FAMILY, "symbol": "XAUUSD", "params": PF.B_PARAMS}}

def enabled(): return os.environ.get("RC_PULLBACK_FVG", "1").strip() != "0"
def iso(t): return LS.iso(t)
def h4_at(tc): return FX.h4_trend_at(tc, sid=PF.B_ID)[0]   # mode per ros_fixes.TREND_MODE (structure_ema, 11 Dec 2026)

def build_plan(sig, quote_ask, now, sid, confidence=None):
    """Plan dict for one PENDING signal (pullback limit entry), or (None, reason)."""
    ep, L, Tg = sig["e"], sig["L"], sig["T"]; d = ep - L
    if now > sig["expires_t"]: return None, "PULLBACK_EXPIRED_UNFILLED"
    if quote_ask is not None and quote_ask <= L: return None, "PRICE_AT_OR_BELOW_STOP"
    if E.cost_price("XAUUSD", int(now), ep) >= 0.5 * d: return None, "COST_TOO_HIGH_FOR_STOP"
    tc = sig["tc"]; entry = round(ep, 3)
    ref = float(quote_ask) if quote_ask is not None else entry
    plan = {"direction": "BUY", "status": "PLAN", "confidence": confidence, "entry": entry,
            "entry_zone": {"market": entry, "pullback": round(L, 3)},
            "stop": round(L, 3), "target": round(Tg, 3), "stop_distance": round(d, 3), "r_multiple": PF.B_PARAMS["rr"], "rr": PF.B_PARAMS["rr"],
            "episode_id": "rc:pullback:%s|%s|%d|BUY" % (sid, BROKER, tc), "source": "research_cycle:" + sid, "strategy_id": sid,
            "signal_bar_close_utc": iso(tc), "signal_tf": "M15", "created_at": iso(now),
            "reasons": ["RESEARCH_CYCLE_PULLBACK_FVG_BUY", "CLOSED_M15_BOS", "PULLBACK_LIMIT_PENDING"],
            "rc_limit": entry, "rc_limit_expires_t": int(sig["expires_t"]), "rc_limit_expires_utc": iso(sig["expires_t"]),
            "rc_entry": {"mode": "pullback_limit", "kind": "m15_bullish_fvg_mid", "bars": PF.WAIT, "signal_close": round(sig["sig_close"], 3),
                         "quote_ask": round(ref, 3), "approved": "David pt637u/pt638u 11 Dec 2026"}}
    return plan, None

def main():
    now = time.time()
    prom = {}
    try: prom = json.load(open(os.path.join(STATE, "promoted.json")))
    except (OSError, ValueError): pass
    strats = [s for s in prom.get("strategies", []) if s.get("status") == "in_demo" and s.get("family") == PF.B_FAMILY]
    if os.environ.get("RC_PULLBACK_FORCE") == "1": strats = list(FORCE.values())
    off = not enabled()
    if off: strats = []
    out = {"schema": "abutron.research_cycle.plans.v1", "variant": "pullback_fvg_m15", "generated_at": iso(now), "mode": "RESEARCH_ONLY",
           "execution_enabled": False, "orders_sent": 0, "demo_only": True, "promoted_cycle": prom.get("cycle_id"),
           "max_signal_age_s": MAX_SIGNAL_AGE, "strategies_in_demo": len(strats), "flag_RC_PULLBACK_FVG": "off" if off else "on", "brokers": []}
    rows, diag = [], {}
    if off: diag["_flag"] = "DISABLED_BY_FLAG_RC_PULLBACK_FVG_0"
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
            sigs = PF.scan_b(t5, b5, h4_at)
            pend = [x for x in sigs if x["status"] == "PENDING" and x["expires_t"] >= now]
            if not pend: diag[sid] = "NO_SETUP_PENDING (signals_in_window=%d)" % len(sigs); continue
            sig = pend[-1]
            plan, why = build_plan(sig, float(q.ask), now, sid, st.get("confidence"))
            if plan is None: diag[sid] = why; continue
            rows.append({"symbol": sym, "plan": plan}); diag[sid] = "PLAN_PULLBACK_LIMIT"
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
    print(json.dumps({"pullback_signals": len(rows), "in_demo": len(strats), "diag": diag}))
    return 0

if __name__ == "__main__":
    sys.exit(main())
