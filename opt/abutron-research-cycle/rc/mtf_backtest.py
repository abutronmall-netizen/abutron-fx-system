"""MTF vs H1-only backtest (research only, read-only on history; writes JSON under RC_STATE/mtf)."""
import json, os, sys, time, datetime as dt
sys.path.insert(0, "/opt/abutron-research-cycle/vendor"); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
import engine as E, mtf as M

STATE = os.environ.get("RC_STATE", "/var/lib/abutron-research-cycle"); HIST = os.path.join(STATE, "history")
ARCH = "/var/lib/abutron-research-os/bars"

def load(sym):
    d = np.load(os.path.join(HIST, f"m5_{sym}.npz")); t = d["t"].astype(np.int64); a = d["a"].astype(float)
    rows = {}
    p = os.path.join(HIST, f"live_m5_{sym}.npz")
    if os.path.exists(p):
        c = np.load(p)
        for x, y in zip(c["t"], c["a"]): rows.setdefault(int(x), tuple(map(float, y)))
    for b in ("ic_markets", "fp_markets"):
        try:
            for line in open(os.path.join(ARCH, b, f"{sym}-M5.csv")):
                x = line.strip().split(",")
                if len(x) >= 5: rows.setdefault(int(x[0]), tuple(map(float, x[1:5])))
        except OSError: pass
    lt = np.array(sorted(k for k in rows if k > t[-1]), np.int64)
    if len(lt): t = np.r_[t, lt]; a = np.r_[a, np.array([rows[k] for k in lt])]
    try:   # feed guard + broker-history backfill (David 11 Dec 2026 12:11 SAST)
        import feed_guard as G
        t, a, gi = G.clean(t, a, sym, HIST); G.status(sym, gi, "backtest")
    except ImportError:
        pass
    return t, a

KEEP = ("trades", "win_rate", "avg_r", "total_r", "profit_factor", "max_dd_pct", "sharpe")
def slim(s): return {k: (s or {}).get(k) for k in KEEP}

def main():
    sym = "XAUUSD"; t5, b5 = load(sym); data = {"t": t5, "b": b5}
    t0, t1 = int(t5[0]), int(t5[-1]); ho = E.HOLDOUT_START
    out = {"generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "symbol": sym,
           "period": [E.iso(t0) if hasattr(E, "iso") else t0, t1], "holdout_start": ho, "rows": []}
    def rec(name, kind, fam, p, trades):
        ev = E.evaluate(sym, trades, t0, ho, t1)
        hs = E.stats([x for x in trades if x[0] >= ho], ho, t1)   # always report holdout (research table, not a gate)
        r = {"name": name, "kind": kind, "family": fam, "params": p, "status": ev["status"], "reasons": ev.get("reasons"),
             "dev": slim(ev["dev"]), "folds_positive": ev.get("folds_positive"), "fold_r": [f["total_r"] for f in ev["folds"]],
             "holdout": slim(hs)}
        out["rows"].append(r); return r
    base = {
        "donchian20": ("donchian_breakout", {"atr_k": 3.0, "hold_h": 48, "n": 20, "rr": 3.0, "tf": "H1", "trend": 200}),
        "donchian55": ("donchian_breakout", {"atr_k": 3.0, "hold_h": 48, "n": 55, "rr": 2.0, "tf": "H1", "trend": 200}),
        "momentum": ("momentum", {"atr_k": 2.5, "hold_h": 24, "n": 12, "rr": 3.0, "tf": "H1", "thr": 2.5, "trend": 200}),
        "session": ("session_range", {"rs": 0, "re": 7, "end": 12, "buf": 0.1, "cap": 2.0, "rr": 2.0, "hold_h": 8}),
    }
    h1_trades = {}
    for k, (fam, p) in base.items():
        tr = E.run_experiment(sym, data, fam, p); rec(k + " (current H1-only, backtest time exit)", "h1_only", fam, p, tr)
        q = dict(p, hold_h=M.NO_TIME_EXIT_H); tr2 = E.run_experiment(sym, data, fam, q)
        rec(k + " (current H1-only, as traded live: SL/TP only)", "h1_only_live", fam, q, tr2); h1_trades[k] = tr2
    mbase = {
        "donchian20": ("mtf_donchian", {"n": 20, "h1_trend": 200, "rr": 3.0}),
        "donchian55": ("mtf_donchian", {"n": 55, "h1_trend": 200, "rr": 2.0}),
        "momentum": ("mtf_momentum", {"n": 12, "thr": 2.5, "h1_trend": 200, "rr": 3.0}),
        "session": ("mtf_session", {"rs": 0, "re": 7, "end": 15, "buf": 0.1, "rr": 2.0}),
    }
    best = {}
    for k, (fam, p0) in mbase.items():
        cands = []
        for d in M._DIR:
            for en in M._ENT:
                p = dict(p0, dir=d, entry=en, arm_h=6, floor_k=1.0, cap_k=3.0, hold_h=M.NO_TIME_EXIT_H)
                tr = M.run(sym, t5, b5, fam, p)
                r = rec("%s MTF H4=%s H1=trigger M15=%s" % (k, d, en), "mtf_variant", fam, p, tr)
                cands.append((r, p))
        ok = [c for c in cands if (c[0]["dev"]["trades"] or 0) >= 30]
        pick = max(ok or cands, key=lambda c: (c[0]["dev"]["avg_r"] if c[0]["dev"]["avg_r"] is not None else -9))
        best[k] = (fam, pick[1]); pick[0]["selected_by_dev_avg_r"] = True
    # combined MTF book with the cross-strategy rule: one trade per direction per H1 confirmation
    allt = []
    for k, (fam, p) in best.items():
        allt += [(x, c, k) for x, c in M.trades_with_conf(sym, t5, b5, fam, p)]
    allt.sort(key=lambda z: z[0][0]); seen = set(); kept = []; dup = 0
    for x, c, k in allt:
        key = (c, x[2])
        if key in seen: dup += 1; continue
        seen.add(key); kept.append(x)
    rec("MTF book (4 strategies, 1 trade per direction per H1 confirmation)", "mtf_book", "book", {"dropped_duplicates": dup}, kept)
    oldb = sorted([x for v in h1_trades.values() for x in v if True], key=lambda x: x[0])
    rec("H1-only book (current 3 in-demo + session ref, SL/TP only)", "h1_book", "book", {}, oldb)
    # overlap: MTF trades opened while an H1-only trade in the SAME direction was open
    iv = [(x[0], x[1], x[2]) for k in ("donchian20", "donchian55", "momentum") for x in h1_trades[k]]
    ov = sum(1 for x in kept if any(a <= x[0] < b and s == x[2] for a, b, s in iv))
    out["overlap"] = {"mtf_book_trades": len(kept), "opened_while_h1only_same_dir_open": ov}
    both = sorted(kept + [x for k in ("donchian20", "donchian55", "momentum") for x in h1_trades[k]], key=lambda x: x[0])
    rec("MTF book + current 3 H1-only together", "both_book", "book", {}, both)
    out["selected"] = {k: {"family": f, "params": p, "id": E.hyp_id(f, p) + ":" + sym} for k, (f, p) in best.items()}
    os.makedirs(os.path.join(STATE, "mtf"), exist_ok=True)
    path = os.path.join(STATE, "mtf", "backtest-%s.json" % time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()))
    json.dump(out, open(path, "w"), indent=1)
    for r in out["rows"]:
        d, h = r["dev"], r["holdout"]
        print("%-70s | dev n=%s wr=%s pf=%s avgR=%s dd=%s | ho n=%s wr=%s pf=%s avgR=%s dd=%s | folds+=%s %s%s" % (
            r["name"][:70], d["trades"], d["win_rate"], d["profit_factor"], d["avg_r"], d["max_dd_pct"],
            h["trades"], h["win_rate"], h["profit_factor"], h["avg_r"], h["max_dd_pct"], r["folds_positive"], r["status"],
            " <SELECTED" if r.get("selected_by_dev_avg_r") else ""))
    print(json.dumps(out["overlap"])); print(json.dumps(out["selected"])); print(path)

if __name__ == "__main__":
    main()
