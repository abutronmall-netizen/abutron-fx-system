"""Nightly research cycle runner. RESEARCH ONLY: reads history, writes JSON under STATE. No broker access."""
from __future__ import annotations
import json, os, sys, time, random, math, glob, itertools, datetime as dt, tempfile, traceback
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import engine as E

STATE = os.environ.get("RC_STATE", "/var/lib/abutron-research-cycle")
HIST = os.environ.get("RC_HIST", os.path.join(STATE, "history"))
LIVE = os.environ.get("RC_LIVE_BARS", "/var/lib/abutron-research-os/bars/ic_markets:/var/lib/abutron-research-os/bars-ic-basis/justmarkets:/var/lib/abutron-research-os/bars-ic-basis/ultima").split(":")
ROS_OUTCOMES = os.environ.get("RC_ROS_OUTCOMES", "/var/lib/abutron-research-os/outcomes.jsonl")
MAX_S = float(os.environ.get("RC_MAX_SECONDS", "5400"))
N_HYP = int(os.environ.get("RC_HYPOTHESES", "48"))
DEMO_FLOOR = 0.85

def iso(ts): return dt.datetime.fromtimestamp(int(ts), dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
def now_iso(): return iso(time.time())
def rj(p, d=None):
    try: return json.load(open(p))
    except Exception: return d
def wj(p, obj):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(p), prefix=".rc-")
    with os.fdopen(fd, "w") as f: json.dump(obj, f, separators=(",", ":"))
    os.chmod(tmp, 0o644); os.replace(tmp, p)

# ------------------------------------------------------------------ hypothesis generator (self-learning)
def grid_iter(family):
    g = E.FAMILIES[family]["grid"]; keys = sorted(g)
    for vals in itertools.product(*[g[k] for k in keys]):
        p = dict(zip(keys, vals))
        if family == "ema_cross" and p["fast"] >= p["slow"]: continue
        yield p

def mutate(family, params, rng):
    g = E.FAMILIES[family]["grid"]; keys = [k for k in g if len(g[k]) > 1]
    out = []
    for k in keys:
        vals = g[k]; i = vals.index(params[k]) if params[k] in vals else 0
        for j in (i - 1, i + 1):
            if 0 <= j < len(vals):
                q = dict(params); q[k] = vals[j]
                if family == "ema_cross" and q["fast"] >= q["slow"]: continue
                out.append(q)
    rng.shuffle(out); return out

def generate(library, cycle_no, rng):
    tested = library.setdefault("hypotheses", {})
    picks = []
    # baseline every night: the current Research OS logic itself (3 confidence floors)
    for p in grid_iter("ros_baseline"): picks.append(("ros_baseline", p, "baseline"))
    budget = N_HYP
    # exploit: neighbours of the best DEVELOPMENT scores (holdout numbers are never used here)
    scored = sorted(((h["best_dev_avg_r"], hid) for hid, h in tested.items() if h.get("best_dev_avg_r") is not None and h["family"] != "ros_baseline"), reverse=True)
    n_exploit = 0 if cycle_no == 1 else budget // 2
    seen = set(tested) | {E.hyp_id(f, p) for f, p, _ in picks}
    for _, hid in scored:
        if n_exploit <= 0: break
        h = tested[hid]
        for q in mutate(h["family"], h["params"], rng):
            qid = E.hyp_id(h["family"], q)
            if qid in seen: continue
            picks.append((h["family"], q, f"mutation of {hid}")); seen.add(qid); n_exploit -= 1; break
    # explore: untested grid points, family-balanced
    fams = [f for f in E.FAMILIES if f != "ros_baseline"]
    pools = {f: [p for p in grid_iter(f) if E.hyp_id(f, p) not in seen] for f in fams}
    for f in pools: rng.shuffle(pools[f])
    while len(picks) - 3 < budget and any(pools.values()):
        for f in fams:
            if pools[f] and len(picks) - 3 < budget:
                p = pools[f].pop(); picks.append((f, p, "exploration")); seen.add(E.hyp_id(f, p))
    return picks

# ------------------------------------------------------------------ baseline vs live graded record
def live_record():
    rows = []
    try:
        for line in open(ROS_OUTCOMES):
            try: rows.append(json.loads(line))
            except ValueError: pass
    except OSError:
        return None
    out = {}
    for b in ("ic_markets", "justmarkets", "ultima"):
        R = [float(r["r"]) for r in rows if r.get("broker") == b and r.get("r") is not None]
        if R: out[b] = {"graded": len(R), "win_rate": round(float(np.mean([x > 0 for x in R])), 3), "avg_r": round(float(np.mean(R)), 3), "sum_r": round(float(sum(R)), 2)}
    if rows:
        out["since"] = min(r.get("scan_at", "") for r in rows); out["until"] = max(r.get("resolved_at", "") or "" for r in rows)
    return out


def grade_demo(strategies):
    """Grade every published live plan (strategy-plans-ledger.jsonl) on the Research OS M5 archive with the SAME model as
    the backtest (entry = open of first M5 bar after the signal bar close, SL-first, gap fills, costs). Model-graded, not
    broker fills. IC plans drive the band; JustMarkets and Ultima plans are graded on their own archives (by_feed). Only trades whose exit is inside the archive count."""
    led = os.path.join(STATE, "strategy-plans-ledger.jsonl"); arch = os.environ.get("RC_ROS_BARS", "/var/lib/abutron-research-os/bars")
    rows = []
    try:
        for line in open(led):
            try: rows.append(json.loads(line))
            except ValueError: pass
    except OSError:
        return {}
    FEEDS = ("ic_markets", "justmarkets", "ultima")   # IC is the primary record (drives the degradation band); JM/Ultima graded on their own native M5 archives
    by = {}
    for r in rows:
        if r.get("broker") not in FEEDS or not r.get("strategy_id"): continue
        by.setdefault((r["strategy_id"], r["broker"]), []).append(r)
    cache = {}
    def grade(sid, broker, rs):
        st = strategies.get(sid) or {}; sym = rs[0].get("symbol"); hold_h = float((st.get("params") or {}).get("hold_h", 48))
        ck = (broker, sym)
        if ck not in cache:
            t, a = [], []
            try:
                for line in open(os.path.join(arch, broker, f"{sym}-M5.csv")):
                    x = line.strip().split(",")
                    if len(x) >= 5: t.append(int(x[0])); a.append([float(v) for v in x[1:5]])
            except OSError:
                pass
            cache[ck] = (np.array(t, np.int64), np.array(a, float).reshape(-1, 4))
        t5, b5 = cache[ck]
        if len(t5) < 2: return None
        trades = []
        for r in rs:
            try:
                tc = int(dt.datetime.strptime(r["signal_bar_close_utc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc).timestamp())
                side = 1 if r["direction"] == "BUY" else -1
                tr = E.simulate(sym, t5, b5, np.array([tc]), np.array([side]), np.array([float(r["stop_distance"])]), np.array([float(r["rr"])]), hold_h)
            except Exception:
                continue
            if tr and (tr[0][4] != "TIME" or tr[0][1] - tr[0][0] >= hold_h * 3600) and tr[0][1] <= int(t5[-1]) + 300:
                trades.append(tr[0])
        n = len(trades); R = [x[3] for x in trades]
        return {"n": n, "published": len(rs), "avg_r": round(sum(R) / n, 4) if n else None, "sum_r": round(sum(R), 3),
                "win_rate": round(sum(1 for x in R if x > 0) / n, 4) if n else None, "graded_at": now_iso(), "basis": "model fills on Research OS M5 archive (%s)" % broker}
    out = {}
    for (sid, broker), rs in by.items():
        g = grade(sid, broker, rs)
        if g is None: continue
        if broker == "ic_markets":
            out.setdefault(sid, {}).update(g)
        else:
            out.setdefault(sid, {}).setdefault("by_feed", {})[broker] = g
    for sid, v in out.items():   # strategies graded only on JM/Ultima keep a neutral primary record (never feeds the demotion band)
        v.setdefault("n", 0); v.setdefault("avg_r", None)
    wj(os.path.join(STATE, "demo-graded.json"), out)
    return out


def main():
    t_start = time.time(); rng = random.Random(int(t_start) // 86400)
    os.makedirs(os.path.join(STATE, "history-cycles"), exist_ok=True)
    library = rj(os.path.join(STATE, "library.json"), {"hypotheses": {}, "strategies": {}, "cycles": 0})
    cycle_no = int(library.get("cycles", 0)) + 1
    cycle_id = "C%04d-%s" % (cycle_no, dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d"))
    wj(os.path.join(STATE, "latest-running.json"), {"cycle_id": cycle_id, "status": "running", "started_at": iso(t_start)})
    # data
    data, data_info = {}, {}
    for sym in E.SYMBOLS:
        t, a, info = E.load_symbol(HIST, LIVE, sym)
        data_info[sym] = info
        if t is None: continue
        data[sym] = {"t": t, "b": a}
        for k in ("hist_from", "hist_to", "to"):
            if k in info: info[k + "_iso"] = iso(info[k])
    man = rj(os.path.join(HIST, "manifest.json"), {})
    for sym in data_info:
        m = man.get(sym, {}); data_info[sym].update(source=m.get("source"), note=m.get("note", ""))
        if sym in data:
            t = data[sym]["t"]; dev_days = (min(E.HOLDOUT_START, t[-1]) - t[0]) / 86400; ho_days = max(0, (t[-1] - E.HOLDOUT_START) / 86400)
            gaps = np.diff(t); gi = np.flatnonzero(gaps > 5 * 86400)
            data_info[sym].update(dev_days=round(float(dev_days)), holdout_days=round(float(ho_days)),
                                  gaps_over_5d=[[iso(t[i]), iso(t[i + 1])] for i in gi][:20],
                                  status="OK" if dev_days > 500 and ho_days > 200 and len(t) > 100000 else "PARTIAL")
    picks = generate(library, cycle_no, rng)
    experiments, backtests_full = [], []
    timeboxed = False
    for n_h, (fam, params, origin) in enumerate(picks):
        if time.time() - t_start > 0.85 * MAX_S:
            timeboxed = True; break
        hid = E.hyp_id(fam, params)
        h = library["hypotheses"].setdefault(hid, {"family": fam, "params": params, "first_cycle": cycle_no, "origin": origin})
        h["last_cycle"] = cycle_no; best = None
        for sym, d in data.items():
            t0 = time.time()
            try:
                trades = E.run_experiment(sym, d, fam, params)
                ev = E.evaluate(sym, trades, int(d["t"][0]), E.HOLDOUT_START, int(d["t"][-1]))
            except Exception as exc:
                ev = {"status": "error", "stage": "run", "reasons": ["ERROR_" + type(exc).__name__ + ":" + str(exc)[:80]], "dev": None, "folds": [], "holdout": None}
                trades = []
            sid = hid + ":" + sym
            gross = [x[5] for x in trades if x[0] < E.HOLDOUT_START]
            exp = {"id": sid, "hypothesis_id": hid, "family": fam, "params": params, "symbol": sym, "origin": origin,
                   "status": ev["status"], "stage": ev.get("stage"), "reasons": ev.get("reasons", []), "dev": ev.get("dev"),
                   "dev_gross_avg_r": round(float(np.mean(gross)), 4) if gross else None,
                   "folds": ev.get("folds"), "folds_positive": ev.get("folds_positive"), "holdout": ev.get("holdout"),
                   "holdout_opened": ev.get("holdout_opened", False), "runtime_s": round(time.time() - t0, 2)}
            if ev.get("holdout") and ev["holdout"].get("trades"):
                ho = ev["holdout"]; exp["confidence_demo"] = round(E.wilson_lower(ho["win_rate"], ho["trades"]), 3)
            experiments.append(exp)
            if fam == "ros_baseline" or ev["status"] in ("passed", "validating"):
                full = E.stats(trades, int(d["t"][0]), int(d["t"][-1]), curve=True) if trades else E.stats([])
                backtests_full.append({"id": sid, "family": fam, "symbol": sym, "params": params, "period_from": iso(d["t"][0]),
                                       "period_to": iso(d["t"][-1]), "full": full, "dev": ev.get("dev"), "holdout": ev.get("holdout"), "status": ev["status"]})
            dv = (ev.get("dev") or {})
            if dv.get("trades", 0) >= 100 and dv.get("avg_r") is not None:
                best = dv["avg_r"] if best is None else max(best, dv["avg_r"])
        h["best_dev_avg_r"] = best
    # walk-forward family selection (anchored): at fold k pick the variant with the best dev R on folds < k
    wf = []
    by = {}
    for e in experiments:
        if e.get("folds"): by.setdefault((e["family"], e["symbol"]), []).append(e)
    for (fam, sym), rows in by.items():
        if len(rows) < 2: continue
        sel_r, picks_k = [], []
        for k in range(1, E.N_FOLDS):
            best = max(rows, key=lambda r: sum(f["total_r"] for f in r["folds"][:k]))
            sel_r.append(best["folds"][k]["total_r"]); picks_k.append(best["hypothesis_id"])
        wf.append({"family": fam, "symbol": sym, "variants": len(rows), "oos_fold_r": sel_r, "oos_total_r": round(sum(sel_r), 2), "picks": picks_k})
    # promotion / demotion
    strategies = library.setdefault("strategies", {})
    exp_by_id = {e["id"]: e for e in experiments}
    try: demo_graded = grade_demo(strategies)
    except Exception: demo_graded = rj(os.path.join(STATE, "demo-graded.json"), {}) or {}
    for e in experiments:
        st = strategies.get(e["id"])
        if e["status"] == "passed":
            if not st or st.get("status") not in ("in_demo",):
                strategies[e["id"]] = {"status": "in_demo", "since": now_iso(), "family": e["family"], "symbol": e["symbol"], "params": e["params"],
                                       "confidence": e.get("confidence_demo"), "holdout": e["holdout"], "cycle": cycle_no}
            else:
                st.update(holdout=e["holdout"], confidence=e.get("confidence_demo"), last_verified=now_iso())
        elif e["status"] == "validating":
            if not st or st.get("status") != "in_demo":
                strategies[e["id"]] = {"status": "validating", "since": (st or {}).get("since", now_iso()), "family": e["family"], "symbol": e["symbol"],
                                       "params": e["params"], "holdout": e["holdout"], "cycle": cycle_no, "reasons": e["reasons"]}
        elif st and st.get("status") == "in_demo":
            st.update(status="demoted", demoted_at=now_iso(), reasons=["REVERIFY_FAILED"] + e["reasons"])
    for sid, st in strategies.items():  # live-demo degradation band
        g = demo_graded.get(sid)
        if st.get("status") == "in_demo" and g and g.get("n", 0) >= 20 and st.get("holdout"):
            ho = st["holdout"]; band = ho["avg_r"] - 2 * 1.5 / math.sqrt(g["n"])
            if g["avg_r"] < band:
                st.update(status="demoted", demoted_at=now_iso(), reasons=[f"DEMO_AVG_R_{g['avg_r']}_BELOW_BAND_{round(band,3)}"])
    promoted = [dict(id=sid, **st) for sid, st in strategies.items() if st.get("status") == "in_demo"]
    # baseline verification
    live = live_record()
    base = [e for e in experiments if e["family"] == "ros_baseline"]
    base_sum = {}
    for cm in (0.45, 0.6, 0.85):
        rows = [e for e in base if e["params"]["conf_min"] == cm and e.get("dev")]
        R = [(e["dev"]["avg_r"] or 0) * e["dev"]["trades"] for e in rows]; N = sum(e["dev"]["trades"] for e in rows)
        G = [(e.get("dev_gross_avg_r") or 0) * e["dev"]["trades"] for e in rows]
        base_sum[str(cm)] = {"dev_trades": N, "dev_avg_r_net": round(sum(R) / N, 4) if N else None, "dev_avg_r_gross": round(sum(G) / N, 4) if N else None,
                             "per_symbol": {e["symbol"]: {"trades": e["dev"]["trades"], "avg_r": e["dev"]["avg_r"], "total_r": e["dev"]["total_r"]} for e in rows}}
    verify = {"backtest": base_sum, "live": live}
    if live and base_sum["0.45"]["dev_avg_r_gross"] is not None:
        mu = base_sum["0.45"]["dev_avg_r_gross"]
        for b in ("ic_markets", "justmarkets", "ultima"):
            if b in live:
                n = live[b]["graded"]; half = 1.96 * 1.6 / math.sqrt(n)  # sd of a -1/+3R bet ~1.6-1.7R
                live[b]["backtest_band_gross"] = [round(mu - half, 3), round(mu + half, 3)]
                live[b]["consistent_with_backtest"] = (mu - half) <= live[b]["avg_r"] <= (mu + half)
        verify["note"] = ("Live record is graded without costs at conf>=0.45 (SL first, 3R, 48h), so it is compared with the GROSS backtest "
                          "of the same rules. Live span is ~1 day, so the band is wide.")
    # counts
    tested = len({e["hypothesis_id"] for e in experiments})
    cnt = {k: sum(1 for e in experiments if e["status"] == k) for k in ("passed", "validating", "rejected", "error")}
    reasons = {}
    for e in experiments:
        if e["status"] in ("rejected", "error", "validating"):
            for r in e["reasons"]:
                k = r.split("_")[0] + "_" + "_".join(x for x in r.split("_")[1:] if not any(ch.isdigit() for ch in x))
                reasons[k] = reasons.get(k, 0) + 1
    finished = time.time()
    status = "complete" if not timeboxed else "complete_timeboxed"
    lib_view = []
    for sid, st in sorted(strategies.items()):
        lib_view.append({"id": sid, **{k: st.get(k) for k in ("status", "family", "symbol", "params", "since", "confidence", "holdout", "reasons", "demoted_at")}})
    # ---------- Apex shape (schema abutron.research_cycle.v1) ----------
    def nm(fam, p, sym=None):
        q = ",".join(f"{k}={v}" for k, v in sorted(p.items()) if not k.startswith("_"))
        return f"{fam}({q})" + (f" on {E.DISPLAY.get(sym, sym)}" if sym else "")
    KEEP = ("trades", "win_rate", "avg_r", "total_r", "profit_factor", "sharpe", "max_dd_pct", "return_pct_2pct_risk")
    slim = lambda s: ({k: s.get(k) for k in KEEP} if s else None)
    apex_exps = []
    for e in sorted(experiments, key=lambda e: ({"passed": 0, "validating": 1, "rejected": 2, "error": 3}[e["status"]], not e.get("holdout_opened"), -((e.get("dev") or {}).get("total_r") or -1e9))):
        dv, ho = e.get("dev") or {}, e.get("holdout")
        res = (f"dev {dv.get('trades',0)} trades, {dv.get('total_r')}R net, PF {dv.get('profit_factor')}, {e.get('folds_positive')}/{E.N_FOLDS} folds +"
               + (f" | holdout {ho['trades']} trades, {ho['total_r']}R, PF {ho['profit_factor']}, Sharpe {ho['sharpe']}, DD {ho['max_dd_pct']}%" if ho else " | holdout sealed")
               + f" | {', '.join(e['reasons'])}")
        apex_exps.append({"id": e["id"], "name": nm(e["family"], e["params"], e["symbol"]), "status": e["status"], "family": e["family"], "symbol": E.DISPLAY.get(e["symbol"], e["symbol"]),
                          "hypothesis": f"{e['family']} {e['origin']}", "result": res, "reasons": e["reasons"], "started_at": iso(t_start), "finished_at": iso(finished),
                          "dev": slim(dv), "holdout": slim(ho), "fold_r": [f["total_r"] for f in (e.get("folds") or [])], "folds_positive": e.get("folds_positive"),
                          "holdout_opened": e.get("holdout_opened"), "confidence_demo": e.get("confidence_demo")})
    apex_bts = []
    for b in sorted(backtests_full, key=lambda b: (b["status"] != "passed", b["family"] != "ros_baseline", -(b["full"].get("total_r") or -1e9))):
        ho = b.get("holdout") or {}
        f = b["full"]
        apex_bts.append({"id": b["id"], "name": nm(b["family"], b["params"]), "symbol": E.DISPLAY.get(b["symbol"], b["symbol"]), "status": b["status"],
                         "period": b["period_from"][:10] + " → " + b["period_to"][:10],
                         "metrics": {"n": f.get("trades"), "sum_r": f.get("total_r"), "win_rate": f.get("win_rate"), "avg_r": f.get("avg_r"),
                                     "profit_factor": f.get("profit_factor"), "sharpe": f.get("sharpe"), "max_dd": f.get("max_dd_pct"),
                                     "oos_sharpe": ho.get("sharpe"), "oos_n": ho.get("trades"), "oos_sum_r": ho.get("total_r"), "oos_pf": ho.get("profit_factor")},
                         "equity": f.get("equity", [])})
    apex_strats = []
    for s in lib_view:
        ho = s.get("holdout") or {}
        g = demo_graded.get(s["id"], {})
        apex_strats.append({"id": s["id"], "name": nm(s["family"], s["params"], s["symbol"]), "broker": "FP + IC demos" if s["status"] == "in_demo" else "none (not trading)",
                            "status": {"in_demo": "in demo", "validating": "validating", "demoted": "demoted", "rejected": "rejected"}.get(s["status"], s["status"]),
                            "confidence": s.get("confidence"), "since": s.get("since"), "reasons": s.get("reasons"),
                            "metrics": {"episodes": g.get("n", 0), "resolved": g.get("n", 0), "win_rate": ho.get("win_rate"), "avg_r": ho.get("avg_r"),
                                        "sum_r": ho.get("total_r"), "profit_factor": ho.get("profit_factor"), "oos_sharpe": ho.get("sharpe"), "max_dd": ho.get("max_dd_pct"), "oos_n": ho.get("trades")}})
    for e in experiments:  # holdout-opened rejects are shown in the library as rejected (with their real OOS numbers)
        if e["status"] == "rejected" and e.get("holdout_opened") and e["id"] not in strategies:
            ho = e["holdout"] or {}
            apex_strats.append({"id": e["id"], "name": nm(e["family"], e["params"], e["symbol"]), "broker": "none (not trading)", "status": "rejected",
                                "confidence": e.get("confidence_demo"), "since": iso(finished), "reasons": e["reasons"],
                                "metrics": {"episodes": 0, "resolved": 0, "win_rate": ho.get("win_rate"), "avg_r": ho.get("avg_r"), "sum_r": ho.get("total_r"),
                                            "profit_factor": ho.get("profit_factor"), "oos_sharpe": ho.get("sharpe"), "max_dd": ho.get("max_dd_pct"), "oos_n": ho.get("trades")}})
    for s in apex_strats:
        m = next((e for e in experiments if e["id"] == s["id"]), None)
        if m:
            s.update(family=m["family"], symbol=E.DISPLAY.get(m["symbol"], m["symbol"]), params=m["params"], dev=slim(m.get("dev")),
                     fold_r=[f["total_r"] for f in (m.get("folds") or [])], equity=((m.get("holdout") or {}).get("equity") or []))
    out = {"schema": E.SCHEMA, "generated_at": iso(finished), "cycle_id": cycle_id, "cycle": cycle_no, "status": status,
           "mode": "RESEARCH_ONLY", "execution_enabled": False, "live_locked": True, "orders_sent": 0,
           "started_at": iso(t_start), "finished_at": iso(finished), "runtime_s": round(finished - t_start, 1),
           "summary": {"hypotheses_tested": tested, "experiments": len(experiments), **cnt, "promoted_to_demo": len(promoted),
                       "holdouts_opened": sum(1 for e in experiments if e.get("holdout_opened")), "rejection_reasons": reasons,
                       "demo_confidence_floor": DEMO_FLOOR,
                       "promoted_tradeable_at_floor": sum(1 for p in promoted if (p.get("confidence") or 0) >= DEMO_FLOOR)},
           "gate": E.GATE, "holdout_start": iso(E.HOLDOUT_START), "folds": E.N_FOLDS, "risk_per_trade": E.RISK,
           "costs": {k: {"spread_peak": v[0], "spread_offpeak": v[1], "commission_rt": v[2], "slippage_per_fill": v[3], "relative_to_price": v[4]} for k, v in E.COSTS.items()},
           "data": data_info, "baseline_verification": verify, "walk_forward_selection": sorted(wf, key=lambda w: -w["oos_total_r"]),
           "experiments": apex_exps, "backtests": apex_bts, "strategies": apex_strats, "promoted": promoted,
           "method": ("M5 bars; signals on closed bars, entry next M5 open; SL-first when a bar touches both; gap fills at open; "
                      "costs = spread(peak/off-peak) + commission + 2x slippage; dev = data start..holdout_start split into 5 chronological folds; "
                      "holdout sealed (opened only for dev-gate passers, never used by the generator); one position per strategy/symbol; 2% fixed-fractional equity for DD/Sharpe.")}
    full = dict(out, experiments_full=experiments)
    hist_path = os.path.join(STATE, "history-cycles", f"cycle-{cycle_no:04d}.json")
    wj(hist_path, full); wj(os.path.join(STATE, "latest-full.json"), full); wj(os.path.join(STATE, "latest.json"), out)
    wj(os.path.join(STATE, "promoted.json"), {"schema": "abutron.research_cycle.promoted.v1", "generated_at": iso(finished), "cycle_id": cycle_id,
                                              "demo_only": True, "live_locked": True, "strategies": promoted})
    library["cycles"] = cycle_no; library["last_cycle_id"] = cycle_id
    wj(os.path.join(STATE, "library.json"), library)
    try: os.unlink(os.path.join(STATE, "latest-running.json"))
    except OSError: pass
    print(json.dumps({"cycle_id": cycle_id, "status": status, "runtime_s": out["runtime_s"], **out["summary"]}))
    return 0

if __name__ == "__main__":
    sys.exit(main())
