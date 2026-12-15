"""Parity test: live signal code (mom_h4_gold.py) vs the backtest's XAUUSD MOM_H4_e9_21_htf_k1.5_rr3 trades.
usage: parity.py <m5.npz|hist-dir> <backtest_trades.json>"""
import json, os, sys, numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mom_h4_gold as M
src, tj = sys.argv[1], sys.argv[2]
if os.path.isdir(src):
    M.HIST = src; M.ARCH_CSV = "/nonexistent"
    srcs = M.load_sources(); m5 = M.merge_m5(srcs)
else:
    d = np.load(src); m5 = dict(t=d["t"].astype(np.int64), o=d["o"], h=d["h"], l=d["l"], c=d["c"])
bt = json.load(open(tj))
sigs = M.signals_all(m5)
book = M.simulate_book(sigs, m5)
print("m5 bars %d  %s .. %s" % (len(m5["t"]), M.now_iso(m5["t"][0]), M.now_iso(m5["t"][-1])))
print("raw signals (trend ok, entry bar exists): %d ; after 3xcost + one-at-a-time: %d ; backtest trades: %d" % (len(sigs), len(book), len(bt["t"])))
ok = True
a_t = [b["entry_t"] for b in book]; b_t = bt["t"]
if a_t != b_t:
    ok = False; sa, sb = set(a_t), set(b_t)
    print("ENTRY TIME MISMATCH only-live:", sorted(sa - sb)[:5], "only-bt:", sorted(sb - sa)[:5])
n = min(len(book), len(b_t))
side_bad = sum(1 for i in range(n) if book[i]["side"] != bt["side"][i])
dfrac_live = np.array([b["dist"] / b["entry"] for b in book[:n]]); dd = np.abs(dfrac_live - np.array(bt["dfrac"][:n])).max() if n else 0
R_live = np.array([b["R"] for b in book[:n]]); rr = np.abs(R_live - np.array(bt["R"][:n])).max() if n else 0
print("side mismatches %d | max |dist/entry - dfrac| %.3g | max |R diff| %.3g" % (side_bad, dd, rr))
print("sum R live %.4f  backtest %.4f ; PF live %.3f backtest %.3f" % (R_live.sum(), np.sum(bt["R"]),
      R_live[R_live > 0].sum() / abs(R_live[R_live < 0].sum()), np.sum([r for r in bt["R"] if r > 0]) / abs(np.sum([r for r in bt["R"] if r < 0]))))
ok = ok and side_bad == 0 and dd < 1e-9 and rr < 1e-6 and len(book) == len(b_t)
print("PARITY", "PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
