"""Dry-run replay of the LIVE decision code (smc_bot.evaluate) on historical closed bars, minute by minute, for a list of signals.
Usage on the server: SMC_* env as the service, python3 replay.py --server HOURS   (bars + signals from the live files, nothing sent)
On the agent box:   python3 replay.py --box FROM_UTC TO_UTC  (bars from the backtest npz, signals from legs_all.csv) -> compare with the backtest."""
import sys, os, json, types, time, datetime as dt
import numpy as np
mode = sys.argv[1]
if mode == "--box":
    fake = types.ModuleType("copier")
    class Refuse(Exception): pass
    fake.Refuse = Refuse; fake.ACCOUNTS = ["9839"]; fake.KIND = {"9839": "IC"}; fake.MARGIN_USE = 0.8; fake.EXPO_CAP_PCT = 0.02
    fake.ROOT = __import__("pathlib").Path("/tmp/smc_replay"); fake.ROOT.mkdir(exist_ok=True); fake.NEWS_ON = False; fake.news_block = lambda t: None
    fake.fam = lambda s: {"fxtv_vip3": "fxtv", "fxtradingvision": "fxtv"}.get(s, s)
    sys.modules["copier"] = fake
    os.environ.update(SMC_STATE="/tmp/smc_replay", SMC_BOT="1", SMC_LOG_ONLY="1")
if mode == "--server":
    os.environ.update(SMC_BOT="1", SMC_LOG_ONLY="1")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import smc_bot as B
if mode == "--server":   # never touch the live bot's log/state: redirect to a scratch dir
    import pathlib
    B.ROOT = pathlib.Path(os.environ.get("REPLAY_DIR", "/var/lib/abutron-tg/smc_dryrun")); B.ROOT.mkdir(exist_ok=True); B.STATE_P = B.ROOT / "replay_state.json"
    B.save_state = lambda: None
B.ST.update(sigs={}, setups={}, m1={}, m5={}, m15={})
def load_box():
    D = np.load('/workspace/telegram/upgrades/xau_m1_ext.npz'); T, O, H, L, C = D['T'], D['O'], D['H'], D['L'], D['C']
    def rs(sec):
        k = T // sec; idx = np.flatnonzero(np.r_[True, k[1:] != k[:-1]]); end = np.r_[idx[1:], len(T)]
        return k[idx] * sec, O[idx], np.maximum.reduceat(H, idx), np.minimum.reduceat(L, idx), C[end - 1]
    for tf, sec in (("m1", 60), ("m5", 300), ("m15", 900)):
        t, o, h, l, c = rs(sec); FAST[tf] = (t.astype(np.int64), o, h, l, c)
    return T, C
FAST = {}
def fast_arr(tf, upto, sec, keep=None):
    t, o, h, l, c = FAST[tf]; j = np.searchsorted(t, upto - sec, side="right")
    i = 0 if keep is None else np.searchsorted(t, upto - keep)
    return dict(t=t[i:j], o=o[i:j], h=h[i:j], l=l[i:j], c=c[i:j], sec=sec)
def run(sigs, t_from, t_to, closes):
    """sigs: list of dict(sid, src, t, sd). Steps 'now' each minute; px = last closed M1 close (conservative: no intrabar price)."""
    out = {}
    m1t = FAST["m1"][0]; cache = {}
    for s in sigs: B.ST["sigs"][s["sid"]] = dict(s)
    for now in range(int(t_from) // 60 * 60, int(t_to), 60):
        if not any(not g.get("done") or (g.get("accts") and not g.get("closed")) for g in B.ST["sigs"].values() if g["t"] <= now): 
            if all(g["t"] > now for g in B.ST["sigs"].values() if not g.get("done")): pass
        live = {k: g for k, g in B.ST["sigs"].items() if g["t"] <= now}
        hidden = {k: g for k, g in B.ST["sigs"].items() if g["t"] > now}
        if not any((not g.get("done")) or (g.get("accts") and not g.get("closed")) for g in live.values()): continue
        px = float(FAST["m1"][4][max(0, np.searchsorted(m1t, now - 60, side="right") - 1)])
        key5 = now // 300
        if key5 not in cache: cache.clear(); cache[key5] = (fast_arr("m5", now, 300, 6 * 86400), fast_arr("m15", now, 900, 12 * 86400))
        b5, b15 = cache[key5]; b1 = fast_arr("m1", now, 60, B.W + 3600 + 60)
        B.ST["sigs"] = live; B.process(now, px, b5, b15, b1, news=False); B.ST["sigs"].update(hidden)
    for k, g in B.ST["sigs"].items():
        out[k] = dict(decision=(g.get("done") or "OPEN") + ("_FILLED" if g.get("filled") else ("_UNFILLED" if g.get("accts") else "")), placed_utc=g.get("placed", ""), wait=g.get("last_wait", ""), **(g.get("levels") or {}))
    for s in sigs:
        if s["sid"] not in out: out[s["sid"]] = dict(decision="OPEN_WINDOW_" + str(B.ST["sigs"][s["sid"]].get("last_wait")))
    return out
if mode == "--box":
    import pandas as pd
    T, C = load_box()
    f, t = [int(dt.datetime.fromisoformat(x).timestamp()) for x in sys.argv[2:4]]
    Lg = pd.read_csv('/workspace/telegram/upgrades/legs_all.csv')
    S = Lg.groupby(['src', 'id']).agg(t=('t', 'first'), side=('side', 'first')).reset_index()
    S = S[(S.t >= f) & (S.t < t)].sort_values('t')
    sigs = [dict(sid="%s:%s" % (r.src, r.id), src=r.src, t=int(r.t), sd=1 if r.side == "BUY" else -1) for r in S.itertuples()]
    res = run(sigs, f, t + B.W + 120, None)
    json.dump(res, open(os.environ.get("ROUT", "/tmp/smc_replay/box_replay.json"), "w"), indent=1, default=str)
    for k, v in res.items(): print(k, v.get("decision"), v.get("placed_utc", ""), v.get("limit", ""), v.get("sl", ""), v.get("tp1", ""), v.get("tp2", ""), v.get("event", ""))

if mode == "--server":
    hours = float(sys.argv[2]); now0 = int(time.time())
    t_exp, out = B.read_bars(B.FEED[0])
    def mk(d, sec):
        ks = sorted(int(k) for k in d); a = np.array([d[str(k)] for k in ks])
        return np.array(ks, dtype=np.int64), a[:, 0], a[:, 1], a[:, 2], a[:, 3]
    FAST["m5"] = mk(out["M5"], 300); FAST["m15"] = mk(out["M15"], 900)
    t1, o1, h1, l1, c1 = mk(out["M1"], 60); t5, o5, h5, l5, c5 = FAST["m5"]; m = t5 + 300 <= t1[0]
    # M1 coverage is ~300 bars: before that, M5 bars stand in as coarse M1 (departure / touch checks only)
    FAST["m1"] = (np.r_[t5[m], t1], np.r_[o5[m], o1], np.r_[h5[m], h1], np.r_[l5[m], l1], np.r_[c5[m], c1])
    B.ST["sig_off"] = 0; sigs = [s for s in B.new_signals() if s["t"] >= now0 - hours * 3600]
    seen = set(); sigs = [s for s in sigs if not (s["sid"] in seen or seen.add(s["sid"]))]
    res = run(sigs, min(s["t"] for s in sigs) if sigs else now0, int(t_exp), None)
    meta = dict(kind="SMC_DRYRUN_REPLAY", hours=hours, bars_until_utc=B.now_iso(t_exp), m1_from_utc=B.now_iso(int(t1[0])), m5_from_utc=B.now_iso(int(t5[0])), n_signals=len(sigs))
    json.dump(dict(meta=meta, decisions=res), open(B.ROOT / "dryrun_decisions.json", "w"), indent=1, default=str)
    print(json.dumps(meta))
    for s in sorted(sigs, key=lambda s: s["t"]):
        v = res[s["sid"]]
        print("%-12s %s %-4s %-26s %s" % (s["sid"], B.now_iso(s["t"])[5:16], "BUY" if s["sd"] == 1 else "SELL", v["decision"],
              " ".join("%s=%s" % (k, v[k]) for k in ("wait", "placed_utc", "otype", "limit", "sl", "sl_src", "tp1", "tp2", "range_lo", "range_hi", "event") if k in v and v[k] != "")))
