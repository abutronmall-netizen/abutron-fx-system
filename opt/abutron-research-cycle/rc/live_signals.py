"""Research Cycle live signal publisher (DEMO only). Runs right after each Research OS scan (ExecStartPost of
abutron-research-os.service, same sandbox: researchos, no network). Reads the EA exports Research OS just staged
(/run/abutron-research-os/{fp,ic}) + the Research OS M5 bar archive, evaluates every promoted (status in_demo) strategy
on the LAST CLOSED bar of its timeframe and writes /var/lib/abutron-research-cycle/strategy-plans.json in the
research-os.json plan shape. No orders, no broker access: runners decide. execution_enabled stays false."""
from __future__ import annotations
import json, os, sys, time, math, tempfile, datetime as dt
sys.path.insert(0, "/opt/abutron-research-cycle/vendor"); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
import engine as E

STATE = os.environ.get("RC_STATE", "/var/lib/abutron-research-cycle")
RUN = os.environ.get("RC_ROS_RUN", "/run/abutron-research-os")
ARCH = os.environ.get("RC_ROS_BARS", "/var/lib/abutron-research-os/bars")
OUT = os.path.join(STATE, "strategy-plans.json")
LEDGER = os.path.join(STATE, "strategy-plans-ledger.jsonl")

def iso(ts): return dt.datetime.fromtimestamp(int(ts), dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def wj(p, obj):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(p), prefix=".rcsig-")
    with os.fdopen(fd, "w") as f: json.dump(obj, f, indent=1)
    os.chmod(tmp, 0o644); os.replace(tmp, p)

def snapshots():
    sys.path.insert(0, os.environ.get("RC_ROS_SRC", "/opt/abutron-research-os/src"))
    from app.data.broker_files import read_ic_exports, read_jm_exports, read_um_exports
    out = {}
    feeds = os.environ.get("RC_FEEDS", "/var/lib/abutron-research-os/feeds")
    for key, fn, d in (("ic_markets", read_ic_exports, os.path.join(RUN, "ic")), ("justmarkets", read_jm_exports, os.path.join(feeds, "justmarkets")),
                       ("ultima", read_um_exports, os.path.join(feeds, "ultima"))):
        try: out[key] = fn(d, key)
        except Exception as exc: out[key] = exc
    return out

def arr(bars, now, sec):
    rows = [(b.open_utc, b.open, b.high, b.low, b.close) for b in bars if b.open_utc + sec <= now]
    if not rows: return np.zeros(0, np.int64), np.zeros((0, 4))
    rows.sort(); t = np.array([r[0] for r in rows], np.int64); a = np.array([r[1:] for r in rows], float); return t, a

def archive_m5(broker, sym):
    t, a = [], []
    try:
        for line in open(os.path.join(ARCH, broker, f"{sym}-M5.csv")):
            x = line.strip().split(",")
            if len(x) >= 5: t.append(int(x[0])); a.append([float(v) for v in x[1:5]])
    except OSError:
        pass
    return np.array(t, np.int64), np.array(a, float).reshape(-1, 4)

def merge(t1, a1, t2, a2):
    if not len(t1): return t2, a2
    if not len(t2): return t1, a1
    m = t2 > t1[-1]; return np.r_[t1, t2[m]], np.r_[a1, a2[m]]

def need(fam, p):
    return int(max(p.get("slow", 0), p.get("trend", 0), p.get("n", 0) + 1, 60) + 20)

def evaluate(strat, snap, broker, now):
    fam, p, sym = strat["family"], strat["params"], strat["symbol"]
    if fam == "ros_baseline":
        return None, "BASELINE_IS_RESEARCH_OS_ITSELF"   # already routed as the regular Research OS plan
    if fam != "session_range" and not (E.FAMILIES.get(fam) or {}).get("fn"):
        return None, "OWN_PLAN_WRITER"   # mtf_* / lineup_* have their own writers (11 Dec 2026 fix for KeyError)
    per = snap.bars.get(sym) or {}
    q = snap.quotes.get(sym)
    if q is None: return None, "NO_QUOTE"
    t5, a5 = arr(per.get("M5", []), now, 300)
    ta, aa = archive_m5(broker, sym); t5, a5 = merge(ta, aa, t5, a5)
    if fam == "session_range":
        if len(t5) < 300: return None, "WARMING_UP_M5_%d" % len(t5)
        side, dist, rr = E.s_session_range(t5, a5, p); tclose = t5 + 300
    else:
        tf = p["tf"]; sec = E.TF[tf]
        tt, bb = arr(per.get(tf, []), now, sec)
        if len(t5):
            rt, rb = E.resample(t5, a5, sec)
            keep = rt + sec <= now; rt, rb = rt[keep], rb[keep]
            if len(rt) > len(tt): tt, bb = rt, rb
        if len(tt) < need(fam, p): return None, "WARMING_UP_%s_%d_OF_%d" % (tf, len(tt), need(fam, p))
        side, dist, rr = E.FAMILIES[fam]["fn"](bb, p); tclose = tt + sec
    if not len(side): return None, "NO_BARS"
    i = len(side) - 1
    if side[i] == 0: return None, "NO_SETUP_ON_LAST_CLOSED_BAR"
    if now - tclose[i] > 20 * 60: return None, "LAST_SIGNAL_TOO_OLD"
    s = int(side[i]); d = float(dist[i]); R = float(rr[i])
    entry = float(q.ask if s == 1 else q.bid)
    sideS = "BUY" if s == 1 else "SELL"
    plan = {"direction": sideS, "status": "PLAN", "confidence": strat.get("confidence"), "entry": entry,
            "entry_zone": {"market": entry, "pullback": entry - s * 0.25 * d},
            "stop": entry - s * d, "target": entry + s * R * d, "stop_distance": d, "r_multiple": R, "rr": R,
            "episode_id": "rc:%s|%s|%d|%s" % (strat["id"], broker, int(tclose[i]), sideS),
            "source": "research_cycle:" + strat["id"], "strategy_id": strat["id"], "signal_bar_close_utc": iso(tclose[i]),
            "created_at": iso(now), "reasons": ["RESEARCH_CYCLE_" + fam.upper()] + (["HISTORY_PARTLY_SEEDED_FROM_IC"] if getattr(snap, "sources", {}).get("seeded_bars") else [])}
    return plan, "PLAN"

def main():
    now = time.time()
    prom = {}
    try: prom = json.load(open(os.path.join(STATE, "promoted.json")))
    except (OSError, ValueError): pass
    strats = [s for s in prom.get("strategies", []) if s.get("status") == "in_demo"]
    out = {"schema": "abutron.research_cycle.plans.v1", "generated_at": iso(now), "mode": "RESEARCH_ONLY", "execution_enabled": False,
           "orders_sent": 0, "demo_only": True, "promoted_cycle": prom.get("cycle_id"), "strategies_in_demo": len(strats), "brokers": []}
    if strats:
        snaps = snapshots()
        for broker in ("ic_markets", "justmarkets", "ultima"):
            sn = snaps.get(broker)
            if isinstance(sn, Exception) or sn is None:
                out["brokers"].append({"broker": broker, "status": "NO_DATA", "error": str(sn)[:120], "symbols": []}); continue
            rows, diag = [], {}
            for st in strats:
                try: plan, why = evaluate(st, sn, broker, now)
                except Exception as exc: plan, why = None, "ERROR_" + type(exc).__name__
                diag[st["id"]] = why
                if plan: rows.append({"symbol": st["symbol"], "plan": plan})
            out["brokers"].append({"broker": broker, "status": "OK", "symbols": rows, "diagnostics": diag})
            seen = set()
            try:
                for line in open(LEDGER):
                    try: seen.add(json.loads(line).get("episode_id"))
                    except ValueError: pass
            except OSError: pass
            for r in rows:
                if r["plan"]["episode_id"] in seen: continue
                with open(LEDGER, "a") as fh: fh.write(json.dumps(dict(r["plan"], broker=broker, symbol=r["symbol"])) + "\n")
    wj(OUT, out)
    print(json.dumps({"rc_signals": sum(len(b["symbols"]) for b in out["brokers"]), "in_demo": len(strats)}))
    return 0

if __name__ == "__main__":
    sys.exit(main())
