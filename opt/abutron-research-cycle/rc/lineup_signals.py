"""Research Cycle LINEUP plan writer (DEMO only). David approved 11 Dec 2026 00:54 SAST: IC 9839 runs the top 3 + Williams.
Evaluates the in_demo lineup_* strategies on CLOSED M5 bars and writes strategy-plans-lineup.json (same shape/checks as
strategy-plans-mtf.json). No orders, no broker access: the demo runner decides.
  lineup_session  = Asia-range breakout (engine.s_session_range, exactly the +30R 2026 settings: range 00-07 UTC, trade 07-12 UTC,
                    buf 0.1, mid-range stop capped 2 x ATR, TP 2R)
  lineup_williams = Williams volatility breakout C1b (web_candidates.sig_williams): first M5 close beyond UTC-22:00 day open
                    +/- 0.7 x previous-day range; stop 0.7 x previous range; TP 2R. Small diversifier.
Plan stop/target are measured from the live quote (same as live_signals.py): stop = entry -/+ d, target = entry +/- R*d.
A signal is published only while its M5 bar closed <= MAX_SIGNAL_AGE (900 s) ago and the quote has not run > 0.5 d from the signal close."""
from __future__ import annotations
import json, os, sys, time, tempfile, datetime as dt
sys.path.insert(0, "/opt/abutron-research-cycle/vendor"); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
import engine as E
import ros_fixes as FX   # validated fixes, David t607u 11 Dec 2026 02:07 SAST (IC 9839 demo)

STATE = os.environ.get("RC_STATE", "/var/lib/abutron-research-cycle")
RUN = os.environ.get("RC_ROS_RUN", "/run/abutron-rc-mtf")
ARCH = os.environ.get("RC_ROS_BARS", "/var/lib/abutron-research-os/bars")
HIST = os.path.join(STATE, "history")
OUT = os.environ.get("RC_LINEUP_OUT", os.path.join(STATE, "strategy-plans-lineup.json"))
LEDGER = os.environ.get("RC_LINEUP_LEDGER", os.path.join(STATE, "strategy-plans-lineup-ledger.jsonl"))
MAX_SIGNAL_AGE = int(os.environ.get("RC_LINEUP_MAX_SIGNAL_AGE_S", "900"))
LOOKBACK_DAYS = int(os.environ.get("RC_LINEUP_LOOKBACK_DAYS", "12"))
BROKER = "ic_markets"; DAYOFF = 22 * 3600
FORCE = {"lineup_session-asia0712:XAUUSD": {"id": "lineup_session-asia0712:XAUUSD", "family": "lineup_session", "symbol": "XAUUSD",
            "params": {"rs": 0, "re": 7, "end": 12, "buf": 0.1, "cap": 2.0, "rr": 2.0, "hold_h": 720}},
         "lineup_williams-c1b:XAUUSD": {"id": "lineup_williams-c1b:XAUUSD", "family": "lineup_williams", "symbol": "XAUUSD",
            "params": {"K": 0.7, "S": 0.7, "rr": 2.0, "day_open_utc_hour": 22}}}

def iso(ts): return dt.datetime.fromtimestamp(int(ts), dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
def wj(p, obj):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(p), prefix=".rclineup-")
    with os.fdopen(fd, "w") as f: json.dump(obj, f, indent=1)
    os.chmod(tmp, 0o644); os.replace(tmp, p)

def snapshot():
    sys.path.insert(0, "/opt/abutron-research-os/src")
    from app.data.broker_files import read_ic_exports
    return read_ic_exports(os.path.join(RUN, "ic"), BROKER)

def m5_series(sym, snap, now):
    rows = {}
    t0 = now - LOOKBACK_DAYS * 86400
    try:
        d = np.load(os.path.join(HIST, "m5_%s.npz" % sym)); t = d["t"]; a = d["a"]; m = t >= t0
        for x, y in zip(t[m], a[m]): rows[int(x)] = tuple(map(float, y))
    except OSError: pass
    try:
        c = np.load(os.path.join(HIST, "live_m5_%s.npz" % sym))
        for x, y in zip(c["t"], c["a"]):
            if x >= t0: rows[int(x)] = tuple(map(float, y))
    except OSError: pass
    try:
        for line in open(os.path.join(ARCH, BROKER, "%s-M5.csv" % sym)):
            x = line.strip().split(",")
            if len(x) >= 5 and int(x[0]) >= t0: rows[int(x[0])] = tuple(map(float, x[1:5]))
    except OSError: pass
    for b in ((snap.bars.get(sym) or {}).get("M5") or []) if snap is not None else []:
        rows[int(b.open_utc)] = (b.open, b.high, b.low, b.close)
    try:   # feed guard (David 11 Dec 2026 12:11 SAST): drop stale/repeated bars, merge broker backfill, auto-fill holes from MT5 H1
        import feed_guard as G
        rows = G.clean_rows(rows, sym, HIST, t0)
        rows = G.fill_rows_from_h1(rows, ((snap.bars.get(sym) or {}).get("H1") or []) if snap is not None else [], sym, HIST, now=now)
    except ImportError:
        pass
    cut = (int(now) // 300) * 300          # only COMPLETE M5 bars
    ks = sorted(k for k in rows if k < cut)
    return np.array(ks, np.int64), np.array([rows[k] for k in ks], float).reshape(-1, 4)

def sig_williams(t5, b5, K, S):    # identical to web_candidates.sig_williams
    k = (t5 - DAYOFF) // 86400; st = np.r_[0, np.flatnonzero(np.diff(k)) + 1]; en = np.r_[st[1:], len(t5)]
    n = len(t5); side = np.zeros(n, np.int8); dist = np.zeros(n)
    for j in range(1, len(st)):
        a, b = st[j], en[j]; pr = b5[st[j-1]:en[j-1], 1].max() - b5[st[j-1]:en[j-1], 2].min()
        if not pr > 0: continue
        op = b5[a, 0]; c = b5[a:b, 3]
        up = np.flatnonzero(c > op + K * pr); dn = np.flatnonzero(c < op - K * pr)
        iu = up[0] if len(up) else 10**9; idn = dn[0] if len(dn) else 10**9
        if iu == 10**9 and idn == 10**9: continue
        if iu < idn: side[a + iu] = 1; dist[a + iu] = S * pr
        else: side[a + idn] = -1; dist[a + idn] = S * pr
    return side, dist

def main():
    now = time.time()
    prom = {}
    try: prom = json.load(open(os.path.join(STATE, "promoted.json")))
    except (OSError, ValueError): pass
    strats = [s for s in prom.get("strategies", []) if s.get("status") == "in_demo" and str(s.get("family", "")).startswith("lineup_")]
    if os.environ.get("RC_LINEUP_FORCE") == "1": strats = list(FORCE.values())
    out = {"schema": "abutron.research_cycle.plans.v1", "variant": "lineup_m5", "generated_at": iso(now), "mode": "RESEARCH_ONLY",
           "execution_enabled": False, "orders_sent": 0, "demo_only": True, "promoted_cycle": prom.get("cycle_id"),
           "max_signal_age_s": MAX_SIGNAL_AGE, "strategies_in_demo": len(strats), "brokers": []}
    rows, diag = [], {}
    try: snap = snapshot()
    except Exception as exc:  # noqa: BLE001
        snap = None; diag["_snapshot"] = "NO_DATA_" + type(exc).__name__
    cache = {}
    for st in strats:
        sid, fam, p, sym = st["id"], st["family"], st["params"], st["symbol"]
        try:
            if snap is None: diag[sid] = "NO_SNAPSHOT"; continue
            q = snap.quotes.get(sym)
            if q is None: diag[sid] = "NO_QUOTE"; continue
            if sym not in cache: cache[sym] = m5_series(sym, snap, now)
            t5, b5 = cache[sym]
            if len(t5) < 600: diag[sid] = "WARMING_UP_M5_%d" % len(t5); continue
            if now - (t5[-1] + 300) > 900: diag[sid] = "STALE_M5_FEED_%ds" % int(now - (t5[-1] + 300)); continue
            tc = t5 + 300
            if fam == "lineup_session": side, dist, rrv = E.s_session_range(t5, b5, p); R = float(p["rr"])
            elif fam == "lineup_williams": side, dist = sig_williams(t5, b5, p["K"], p["S"]); R = float(p["rr"])
            else: diag[sid] = "UNKNOWN_FAMILY"; continue
            ok = np.flatnonzero((side != 0) & (tc <= now) & (now - tc <= FX.signal_window(sid, MAX_SIGNAL_AGE)))
            if not len(ok): diag[sid] = "NO_SETUP_IN_LAST_%ds" % MAX_SIGNAL_AGE; continue
            i = int(ok[-1]); s = int(side[i]); d = float(dist[i])
            _fx_skip, d, R, _fx = FX.apply(sid, s, int(tc[i]), d, R)   # validated fixes, David t607u 11 Dec 2026 (ros_fixes.py)
            if _fx_skip: diag[sid] = _fx_skip; continue
            _pb = FX.pullback(sid, s, float(b5[i, 3]), d, R, float(b5[i, 1] - b5[i, 2]), int(tc[i]), now)   # pullback limit entry, David 11 Dec 2026 (item B)
            if _pb and _pb.get("_skip"): diag[sid] = _pb["_skip"]; continue
            entry = float(q.ask if s == 1 else q.bid)
            if not _pb and abs(entry - float(b5[i, 3])) > 0.5 * d: diag[sid] = "PRICE_MOVED_%.2fR_FROM_SIGNAL" % (abs(entry - float(b5[i, 3])) / d); continue
            if E.cost_price(sym, int(now), entry) >= 0.5 * d: diag[sid] = "COST_TOO_HIGH_FOR_STOP"; continue
            sideS = "BUY" if s == 1 else "SELL"
            ep = "rc:lineup:%s|%s|%d|%s" % (sid, BROKER, int(tc[i]), sideS)
            plan = {"direction": sideS, "status": "PLAN", "confidence": st.get("confidence"), "entry": entry,
                    "entry_zone": {"market": entry, "pullback": entry - s * 0.25 * d},
                    "stop": entry - s * d, "target": entry + s * R * d, "stop_distance": d, "r_multiple": R, "rr": R,
                    "episode_id": ep, "source": "research_cycle:" + sid, "strategy_id": sid, "signal_bar_close_utc": iso(tc[i]),
                    "signal_tf": "M5", "rc_fix": _fx, "created_at": iso(now), "reasons": ["RESEARCH_CYCLE_" + fam.upper(), "CLOSED_M5_BAR"]}
            if _pb: plan.update(_pb); plan["reasons"].append("PULLBACK_LIMIT_PENDING")
            rows.append({"symbol": sym, "plan": plan}); diag[sid] = "PLAN_PULLBACK_LIMIT" if _pb else "PLAN"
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
    try: out["h4_trend_sidecar"] = FX.write_sidecar(now)   # 9839 runner gate for donchian_breakout-a26b0663
    except Exception as exc:  # noqa: BLE001
        diag["_h4_sidecar"] = "ERROR_" + type(exc).__name__
    wj(OUT, out)
    print(json.dumps({"lineup_signals": len(rows), "in_demo_lineup": len(strats), "diag": diag}))
    return 0

if __name__ == "__main__":
    sys.exit(main())
