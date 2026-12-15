"""Research Cycle CARRY-OVER plan writer (DEMO IC 9839 only, no orders). David Walker 11 Dec 2026 17:32 SAST ("Do it", pt659u).
Evaluates four carry-over setups from the 11 Dec 2026 clean-feed all-symbol rerun (/root/scratch/allsym-r2-20261211T150504Z) on CLOSED bars and
writes strategy-plans-carryover.json (same shape/checks as strategy-plans-lineup.json). The demo runner decides; this file never touches a broker.
  carry_williams-c1c:US100     Williams vol breakout K0.5 S0.7 RR3   (allsym row "C1c Williams K0.5 RR3": 2026 +31.2R PF 1.96, 53 trades)
  carry_williams-c1a:XTIUSD    Williams vol breakout K0.7 S0.7 RR3   (allsym row "C1a Williams RR3":      2026 +28.4R PF 1.71, 61 trades)
  carry_donchian-d20:XTIUSD    H1 Donchian 20, EMA200 trend, stop 3 x ATR14, RR3, no time exit (allsym row "H1 donchian20": +17.5R PF 1.39, 63 trades)
  carry_london_orb-60m:EURUSD  London ORB 60m: range 07-08 UTC, M5-close break +/-10% of range, trade window 08-12 UTC, stop = opposite side of range,
                               RR3, only with the H4 EMA200 direction, one trade/day (allsym row "SES 2a London ORB 60m": +28.7R PF 1.41, 99 trades)
Signal code is copied from the backtest (web_candidates.sig_williams, engine.s_donchian, run_session_variants.orb) so the live signal == the backtest signal.
Plan geometry as lineup_signals.py: stop = entry -/+ d, target = entry +/- R*d from the live quote; published only while the signal bar closed <= 900 s ago."""
from __future__ import annotations
import json, os, sys, time, math, datetime as dt
os.environ.setdefault("RC_LINEUP_LOOKBACK_DAYS", "400")   # EMA200 on H1/H4 needs a long, converged history (checked against 1500 d)
sys.path.insert(0, "/opt/abutron-research-cycle/vendor"); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
import engine as E
import lineup_signals as L

STATE = L.STATE
OUT = os.environ.get("RC_CARRY_OUT", os.path.join(STATE, "strategy-plans-carryover.json"))
LEDGER = os.environ.get("RC_CARRY_LEDGER", os.path.join(STATE, "strategy-plans-carryover-ledger.jsonl"))
MAX_SIGNAL_AGE = int(os.environ.get("RC_CARRY_MAX_SIGNAL_AGE_S", "900"))
BROKER = "ic_markets"
FORCE = {
 "carry_williams-c1c:US100": {"id": "carry_williams-c1c:US100", "family": "carry_williams", "symbol": "US100", "params": {"K": 0.5, "S": 0.7, "rr": 3.0, "day_open_utc_hour": 22}},
 "carry_williams-c1a:XTIUSD": {"id": "carry_williams-c1a:XTIUSD", "family": "carry_williams", "symbol": "XTIUSD", "params": {"K": 0.7, "S": 0.7, "rr": 3.0, "day_open_utc_hour": 22}},
 "carry_donchian-d20:XTIUSD": {"id": "carry_donchian-d20:XTIUSD", "family": "carry_donchian", "symbol": "XTIUSD", "params": {"tf": "H1", "n": 20, "trend": 200, "atr_k": 3.0, "rr": 3.0, "hold_h": 720}},
 "carry_london_orb-60m:EURUSD": {"id": "carry_london_orb-60m:EURUSD", "family": "carry_london_orb", "symbol": "EURUSD", "params": {"rs": 7, "re": 8, "end": 12, "buf": 0.1, "stop": "opposite", "rr": 3.0, "h4_ema200": True}},
}
iso, wj = L.iso, L.wj

def orb(t5, b5, rs, re_, te, buf, h4):   # copy of run_session_variants.orb, stop_mode="opposite"
    day = t5 // 86400; hr = (t5 % 86400) / 3600.0
    side = np.zeros(len(t5), np.int8); dist = np.zeros(len(t5))
    need = max(3, int(0.6 * (re_ - rs) * 12))
    in_rng = (hr >= rs) & (hr < re_); in_win = (hr >= re_) & (hr < te)
    ud = np.unique(day); starts = np.searchsorted(day, ud); ends = np.r_[starts[1:], len(day)]
    for s0, e0 in zip(starts, ends):
        r = np.flatnonzero(in_rng[s0:e0]) + s0
        if len(r) < need: continue
        hi, lo = b5[r, 1].max(), b5[r, 2].min(); rng = hi - lo
        if rng <= 0: continue
        w = np.flatnonzero(in_win[s0:e0]) + s0
        for j in w:
            c = b5[j, 3]; s = 0
            if c > hi + buf * rng: s = 1
            elif c < lo - buf * rng: s = -1
            if s == 0: continue
            if h4 is not None and h4[j] != s: break   # first break of the day against the H4 trend -> no trade that day
            side[j] = s; dist[j] = (c - lo) if s == 1 else (hi - c); break
    side[dist <= 0] = 0
    return side, dist

def h4_dir_at(t5, b5):   # as allsym.py: H4 EMA200 side, known at H4 close, as-of the M5 signal close
    t4, b4 = E.resample(t5, b5, 14400); e4 = E.ema(b4[:, 3], 200); d4 = np.sign(b4[:, 3] - e4).astype(np.int8); d4[:200] = 0
    j = np.searchsorted(t4 + 14400, t5 + 300, side="right") - 1
    return np.where(j >= 0, d4[np.maximum(j, 0)], 0).astype(np.int8)

def signals(fam, p, t5, b5, now):
    """-> (side, dist, R, tclose) arrays on the signal timeframe, only COMPLETE bars."""
    if fam == "carry_williams":
        side, dist = L.sig_williams(t5, b5, p["K"], p["S"]); return side, dist, float(p["rr"]), t5 + 300
    if fam == "carry_london_orb":
        side, dist = orb(t5, b5, p["rs"], p["re"], p["end"], p["buf"], h4_dir_at(t5, b5) if p.get("h4_ema200") else None); return side, dist, float(p["rr"]), t5 + 300
    if fam == "carry_donchian":
        tt, bb = E.resample(t5, b5, 3600); keep = tt + 3600 <= now; tt, bb = tt[keep], bb[keep]
        side, dist, rr = E.s_donchian(bb, p); return side, dist, float(p["rr"]), tt + 3600
    raise KeyError(fam)

def busy_prior(sym, t5, b5, side, dist, R, tc, i):
    """Backtest rule 'one position per strategy/symbol' (engine.simulate busy_until): True while a model trade opened by an earlier signal is still open at signal i."""
    s2 = side.copy(); s2[i:] = 0
    tr = E.simulate(sym, t5, b5, tc, s2, dist, np.full(len(side), R), 720)
    if not tr: return False
    x = tr[-1]
    return x[4] == "TIME" or (x[1] - 300) >= tc[i]

def main():
    now = float(os.environ["RC_CARRY_NOW"]) if os.environ.get("RC_CARRY_TEST") == "1" and os.environ.get("RC_CARRY_NOW") else time.time()
    prom = {}
    try: prom = json.load(open(os.path.join(STATE, "promoted.json")))
    except (OSError, ValueError): pass
    strats = [s for s in prom.get("strategies", []) if s.get("status") == "in_demo" and str(s.get("family", "")).startswith("carry_")]
    if os.environ.get("RC_CARRY_FORCE") == "1": strats = list(FORCE.values())
    out = {"schema": "abutron.research_cycle.plans.v1", "variant": "carryover_demo9839", "generated_at": iso(now), "mode": "RESEARCH_ONLY",
           "execution_enabled": False, "orders_sent": 0, "demo_only": True, "promoted_cycle": prom.get("cycle_id"),
           "max_signal_age_s": MAX_SIGNAL_AGE, "strategies_in_demo": len(strats), "brokers": []}
    rows, diag = [], {}
    try: snap = L.snapshot()
    except Exception as exc:  # noqa: BLE001
        snap = None; diag["_snapshot"] = "NO_DATA_" + type(exc).__name__
    cache = {}
    for st in strats:
        sid, fam, p, sym = st["id"], st["family"], st["params"], st["symbol"]
        try:
            if snap is None: diag[sid] = "NO_SNAPSHOT"; continue
            q = snap.quotes.get(sym)
            if q is None: diag[sid] = "NO_QUOTE"; continue
            if sym not in cache: cache[sym] = L.m5_series(sym, snap, now)
            t5, b5 = cache[sym]
            if len(t5) < 3000: diag[sid] = "WARMING_UP_M5_%d" % len(t5); continue
            if now - (t5[-1] + 300) > 900: diag[sid] = "STALE_M5_FEED_%ds" % int(now - (t5[-1] + 300)); continue
            side, dist, R, tc = signals(fam, p, t5, b5, now)
            ok = np.flatnonzero((side != 0) & (tc <= now) & (now - tc <= MAX_SIGNAL_AGE))
            if not len(ok): diag[sid] = "NO_SETUP_IN_LAST_%ds" % MAX_SIGNAL_AGE; continue
            i = int(ok[-1]); s = int(side[i]); d = float(dist[i])
            if busy_prior(sym, t5, b5, side, dist, R, tc, i): diag[sid] = "BUSY_PRIOR_TRADE_STILL_OPEN_(one position per strategy, as backtested)"; continue
            # price at the signal bar close (M5 series), for the moved-away check
            j = int(np.searchsorted(t5 + 300, tc[i], side="right") - 1); sigpx = float(b5[min(max(j, 0), len(b5) - 1), 3])
            entry = float(q.ask if s == 1 else q.bid)
            if abs(entry - sigpx) > 0.5 * d: diag[sid] = "PRICE_MOVED_%.2fR_FROM_SIGNAL" % (abs(entry - sigpx) / d); continue
            if E.cost_price(sym, int(now), entry) >= 0.5 * d: diag[sid] = "COST_TOO_HIGH_FOR_STOP"; continue
            sideS = "BUY" if s == 1 else "SELL"
            plan = {"direction": sideS, "status": "PLAN", "confidence": st.get("confidence"), "entry": entry,
                    "entry_zone": {"market": entry, "pullback": entry - s * 0.25 * d},
                    "stop": entry - s * d, "target": entry + s * R * d, "stop_distance": d, "r_multiple": R, "rr": R,
                    "episode_id": "rc:carry:%s|%s|%d|%s" % (sid, BROKER, int(tc[i]), sideS), "source": "research_cycle:" + sid, "strategy_id": sid,
                    "signal_bar_close_utc": iso(tc[i]), "signal_tf": "H1" if fam == "carry_donchian" else "M5", "created_at": iso(now),
                    "reasons": ["RESEARCH_CYCLE_" + fam.upper(), "CLOSED_BAR"]}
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
    wj(OUT, out)
    print(json.dumps({"carry_signals": len(rows), "in_demo_carry": len(strats), "diag": diag}))
    return 0

if __name__ == "__main__":
    sys.exit(main())
