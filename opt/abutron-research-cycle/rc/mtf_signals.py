"""Research Cycle MTF plan writer (DEMO only). David t591u 10 Dec 2026: Direction=H4, Confirmation=H1, Entry=M15.
Runs every 15 min (abutron-rc-mtf-signals.timer, :08/:23/:38/:53 = 8 min after each M15 close, right after Research OS
stages the IC feed at :07/:22/:37/:52). Evaluates every promoted in_demo mtf_* strategy on the LAST CLOSED M15 bar and
writes strategy-plans-mtf.json (same shape as strategy-plans.json). No orders, no broker access: the demo runner decides.
Cross-strategy rule: one trade per direction per H1 confirmation -> all MTF strategies share the episode id
rc:mtf:<sym>|<broker>|<H1 confirmation close>|<side>, and only one plan per such id is published."""
from __future__ import annotations
import json, os, sys, time, tempfile, datetime as dt
sys.path.insert(0, "/opt/abutron-research-cycle/vendor"); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
import engine as E, mtf as M
import ros_fixes as FX   # validated fixes, David t607u 11 Dec 2026 02:07 SAST (IC 9839 demo)

STATE = os.environ.get("RC_STATE", "/var/lib/abutron-research-cycle")
RUN = os.environ.get("RC_ROS_RUN", "/run/abutron-research-os")
ARCH = os.environ.get("RC_ROS_BARS", "/var/lib/abutron-research-os/bars")
HIST = os.path.join(STATE, "history")
OUT = os.path.join(STATE, "strategy-plans-mtf.json")
LEDGER = os.path.join(STATE, "strategy-plans-mtf-ledger.jsonl")
MAX_SIGNAL_AGE = int(os.environ.get("RC_MTF_MAX_SIGNAL_AGE_S", "900"))   # one M15 bar
LOOKBACK_DAYS = int(os.environ.get("RC_MTF_LOOKBACK_DAYS", "240"))        # >= 3x EMA200(H4) warm-up
BROKER = "ic_markets"

def iso(ts): return dt.datetime.fromtimestamp(int(ts), dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def wj(p, obj):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(p), prefix=".rcmtf-")
    with os.fdopen(fd, "w") as f: json.dump(obj, f, indent=1)
    os.chmod(tmp, 0o644); os.replace(tmp, p)

def snapshot():
    sys.path.insert(0, "/opt/abutron-research-os/src")
    from app.data.broker_files import read_ic_exports
    return read_ic_exports(os.path.join(RUN, "ic"), BROKER)

def m5_series(sym, snap, now):
    rows = {}
    def put(t, o):
        rows[int(t)] = o   # later sources override earlier (broker bars win)
    t0 = now - LOOKBACK_DAYS * 86400
    try:
        d = np.load(os.path.join(HIST, f"m5_{sym}.npz")); t = d["t"]; a = d["a"]; m = t >= t0
        for x, y in zip(t[m], a[m]): put(x, tuple(map(float, y)))
    except OSError: pass
    try:
        c = np.load(os.path.join(HIST, f"live_m5_{sym}.npz"))
        for x, y in zip(c["t"], c["a"]):
            if x >= t0: put(x, tuple(map(float, y)))
    except OSError: pass
    try:
        for line in open(os.path.join(ARCH, BROKER, f"{sym}-M5.csv")):
            x = line.strip().split(",")
            if len(x) >= 5: put(x[0], tuple(map(float, x[1:5])))
    except OSError: pass
    for b in ((snap.bars.get(sym) or {}).get("M5") or []) if snap is not None else []:
        put(b.open_utc, (b.open, b.high, b.low, b.close))
    try:   # feed guard (David 11 Dec 2026 12:11 SAST): drop stale/repeated bars, merge broker backfill, auto-fill holes from MT5 H1
        import feed_guard as G
        rows = G.clean_rows(rows, sym, HIST, t0)
        rows = G.fill_rows_from_h1(rows, ((snap.bars.get(sym) or {}).get("H1") or []) if snap is not None else [], sym, HIST, now=now)
    except ImportError:
        pass
    cut = (int(now) // 900) * 900          # only COMPLETE M15 buckets
    ks = sorted(k for k in rows if k < cut)
    return np.array(ks, np.int64), np.array([rows[k] for k in ks], float).reshape(-1, 4)

def main():
    now = time.time()
    prom = {}
    try: prom = json.load(open(os.path.join(STATE, "promoted.json")))
    except (OSError, ValueError): pass
    strats = [s for s in prom.get("strategies", []) if s.get("status") == "in_demo" and str(s.get("family", "")).startswith("mtf_")
             and "IC 9839" not in (s.get("paused_for_accounts") or [])]   # lineup 11 Dec 2026: paused by David's order for 9839
    strats.sort(key=lambda s: -(s.get("dev_avg_r") or 0))    # priority when two confirm on the same H1 bar
    out = {"schema": "abutron.research_cycle.plans.v1", "variant": "mtf_h4_h1_m15", "generated_at": iso(now), "mode": "RESEARCH_ONLY",
           "execution_enabled": False, "orders_sent": 0, "demo_only": True, "promoted_cycle": prom.get("cycle_id"),
           "timeframes": {"direction": "H4", "confirmation": "H1", "entry": "M15"}, "max_signal_age_s": MAX_SIGNAL_AGE,
           "strategies_in_demo": len(strats), "brokers": []}
    rows, diag = [], {}
    try:
        snap = snapshot()
    except Exception as exc:  # noqa: BLE001
        snap = None; diag["_snapshot"] = "NO_DATA_" + type(exc).__name__
    cache = {}; taken = set()
    for st in strats:
        sid, fam, p, sym = st["id"], st["family"], st["params"], st["symbol"]
        try:
            if snap is None: diag[sid] = "NO_SNAPSHOT"; continue
            q = snap.quotes.get(sym)
            if q is None: diag[sid] = "NO_QUOTE"; continue
            if sym not in cache: cache[sym] = m5_series(sym, snap, now)
            t5, b5 = cache[sym]
            if len(t5) < 200 * 48: diag[sid] = "WARMING_UP_M5_%d" % len(t5); continue
            tc, side, dist, rr, conf = M.signals(t5, b5, fam, p)
            ok = np.flatnonzero(tc <= now)
            if not len(ok): diag[sid] = "NO_BARS"; continue
            i = int(ok[-1])
            if FX.pullback_on(sid):   # pending pullback limit stays valid for 6 M5 bars after the signal (David 11 Dec 2026, item B)
                _w = np.flatnonzero((side != 0) & (tc <= now) & (now - tc <= FX.signal_window(sid, MAX_SIGNAL_AGE)))
                if len(_w): i = int(_w[-1])
            if side[i] == 0: diag[sid] = "NO_SETUP_ON_LAST_CLOSED_M15"; continue
            if now - tc[i] > FX.signal_window(sid, MAX_SIGNAL_AGE): diag[sid] = "LAST_M15_SIGNAL_TOO_OLD"; continue
            s = int(side[i]); d = float(dist[i]); R = float(rr[i])
            _fx_skip, d, R, _fx = FX.apply(sid, s, int(tc[i]), d, R)   # validated fixes, David t607u 11 Dec 2026 (ros_fixes.py)
            if _fx_skip: diag[sid] = _fx_skip; continue
            _, b15 = E.resample(t5, b5, M.M15)
            level = float(b15[i, 3]) - s * d                       # structural stop level (M15 swing -/+ buffer, clamped)
            _pb = FX.pullback(sid, s, float(b15[i, 3]), d, R, float(b15[i, 1] - b15[i, 2]), int(tc[i]), now)   # pullback limit entry (item B)
            if _pb and _pb.get("_skip"): diag[sid] = _pb["_skip"]; continue
            entry = float(q.ask if s == 1 else q.bid)
            dn = s * (entry - level)
            if not _pb and not (0.5 * d <= dn <= 1.5 * d): diag[sid] = "PRICE_MOVED_%.2fR_FROM_SIGNAL" % ((dn - d) / d); continue
            sideS = "BUY" if s == 1 else "SELL"
            ep = "rc:mtf:%s|%s|%d|%s" % (sym, BROKER, int(conf[i]), sideS)
            if ep in taken: diag[sid] = "DUPLICATE_SAME_H1_CONFIRMATION_DIRECTION"; continue
            taken.add(ep)
            plan = {"direction": sideS, "status": "PLAN", "confidence": st.get("confidence"), "entry": entry,
                    "entry_zone": {"market": entry, "pullback": entry - s * 0.25 * dn},
                    "stop": level, "target": entry + s * R * dn, "stop_distance": dn, "r_multiple": R, "rr": R,
                    "episode_id": ep, "source": "research_cycle:" + sid, "strategy_id": sid,
                    "signal_bar_close_utc": iso(tc[i]), "signal_tf": "M15", "rc_fix": _fx, "confirm_h1_close_utc": iso(conf[i]),
                    "direction_tf": "H4", "h4_dir_mode": p.get("dir"), "m15_entry": p.get("entry"),
                    "created_at": iso(now), "reasons": ["RESEARCH_CYCLE_" + fam.upper(), "H4_DIR_" + sideS, "H1_CONFIRMED", "M15_ENTRY_" + str(p.get("entry")).upper()]}
            if _pb: plan.update(_pb); plan["reasons"].append("PULLBACK_LIMIT_PENDING")
            rows.append({"symbol": sym, "plan": plan}); diag[sid] = "PLAN_PULLBACK_LIMIT" if _pb else "PLAN"
        except Exception as exc:  # noqa: BLE001
            diag[sid] = "ERROR_" + type(exc).__name__ + ":" + str(exc)[:60]
    out["brokers"].append({"broker": BROKER, "status": "OK" if snap is not None else "NO_DATA", "symbols": rows, "diagnostics": diag})
    seen = set()
    try:
        for line in open(LEDGER):
            try: seen.add(json.loads(line).get("strategy_id", "") + "|" + json.loads(line).get("signal_bar_close_utc", ""))
            except ValueError: pass
    except OSError: pass
    with open(LEDGER, "a") as fh:
        for r in rows:
            k = r["plan"]["strategy_id"] + "|" + r["plan"]["signal_bar_close_utc"]
            if k not in seen: fh.write(json.dumps(dict(r["plan"], broker=BROKER, symbol=r["symbol"])) + "\n")
    wj(OUT, out)
    print(json.dumps({"mtf_signals": len(rows), "in_demo_mtf": len(strats), "diag": diag}))
    return 0

if __name__ == "__main__":
    sys.exit(main())
