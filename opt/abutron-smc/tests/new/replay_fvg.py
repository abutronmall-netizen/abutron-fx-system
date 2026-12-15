"""Offline replay of the LIVE decision code (smc_bot.process) minute by minute, LOG_ONLY, fake copier. Modes via env SMC_ENTRY_MODE.
python3 replay_fvg.py OUT.json FROM_UTC TO_UTC   (bars: backtest npz + server bars.json; signals: legs_all.csv + server signals.jsonl)"""
import sys, os, json, types, datetime as dt, pathlib
import numpy as np
fake = types.ModuleType("copier")
class Refuse(Exception): pass
fake.Refuse = Refuse; fake.ACCOUNTS = ["9839"]; fake.KIND = {"9839": "IC"}; fake.MARGIN_USE = 0.8; fake.EXPO_CAP_PCT = 0.03
fake.ROOT = pathlib.Path(os.environ.get("REPLAY_ROOT", "/tmp/smc_replay")); fake.ROOT.mkdir(exist_ok=True); fake.NEWS_ON = False; fake.news_block = lambda t: None
fake.fam = lambda s: {"fxtv_vip3": "fxtv", "fxtradingvision": "fxtv"}.get(s, s)
sys.modules["copier"] = fake
os.environ.update(SMC_BOT="1", SMC_LOG_ONLY="1", SMC_SL_BUF_MODE="atr", SMC_SL_ATR_MULT="0.75", SMC_SL_ATR_LEN="14", SMC_SOURCES="fxtv,pat", SMC_TOL="2.0", SMC_MIN_ROOM="1.0")
os.environ.setdefault("SMC_TP1_CANCEL_FROM", "0")
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import smc_bot as B
B.save_state = lambda: None; B.ROOT = fake.ROOT
for f in fake.ROOT.glob("smc.jsonl"): f.unlink()
FAST = {}
def load():
    D = np.load('/workspace/telegram/upgrades/xau_m1_ext.npz'); T, O, H, L, C = D['T'].astype(np.int64), D['O'], D['H'], D['L'], D['C']
    J = json.load(open(os.path.join(HERE, '..', 'bars.json')))
    def rs(sec):
        k = T // sec; idx = np.flatnonzero(np.r_[True, k[1:] != k[:-1]]); end = np.r_[idx[1:], len(T)]
        return dict(zip((k[idx] * sec).tolist(), zip(O[idx], np.maximum.reduceat(H, idx), np.minimum.reduceat(L, idx), C[end - 1])))
    for tf, sec in (("m1", 60), ("m5", 300), ("m15", 900)):
        d = rs(sec); last = max(d)
        for kk, v in J[tf].items():
            if int(kk) > last: d[int(kk)] = tuple(v)
        ks = sorted(d); a = np.array([d[k] for k in ks], dtype=float)
        FAST[tf] = (np.array(ks, dtype=np.int64), a[:, 0], a[:, 1], a[:, 2], a[:, 3])
def fast_arr(tf, upto, sec, keep):
    t, o, h, l, c = FAST[tf]; j = np.searchsorted(t, upto - sec, side="right"); i = np.searchsorted(t, upto - keep)
    return dict(t=t[i:j], o=o[i:j], h=h[i:j], l=l[i:j], c=c[i:j], sec=sec)
def signals(f, t):
    out = {}
    try:
        import pandas as pd
        Lg = pd.read_csv('/workspace/telegram/upgrades/legs_all.csv')
        S = Lg.groupby(['src', 'id']).agg(t=('t', 'first'), side=('side', 'first')).reset_index()
        for r in S.itertuples():
            if f <= r.t < t: out["%s:%s" % (r.src, r.id)] = dict(sid="%s:%s" % (r.src, r.id), src=r.src, t=int(r.t), sd=1 if r.side == "BUY" else -1)
    except Exception as ex: print("legs_all:", ex)
    for ln in open(os.path.join(HERE, '..', 'srv', 'signals.jsonl')):
        r = json.loads(ln)
        if r.get("symbol") != "XAUUSD" or r.get("side") not in ("BUY", "SELL") or fake.fam(r.get("source", "")) not in ("fxtv", "pat"): continue
        tt = int(dt.datetime.fromisoformat(r["posted_utc"]).timestamp()); src = fake.fam(r["source"])
        if f <= tt < t and not any(abs(v["t"] - tt) < 120 and v["sd"] == (1 if r["side"] == "BUY" else -1) for v in out.values()):
            out[r["signal"]] = dict(sid=r["signal"], src=r["source"], t=tt, sd=1 if r["side"] == "BUY" else -1)
    return sorted(out.values(), key=lambda s: s["t"])
def run(sigs, t_to):
    B.ST.update(sigs={}, setups={}, m1={}, m5={}, m15={}); allg = {s["sid"]: dict(s) for s in sigs}
    t1 = FAST["m1"][0]; tmax = int(t1[-1]) + 60
    for s in sigs:
        B.ST["sigs"] = {k: g for k, g in allg.items() if g["t"] <= s["t"] + B.W}
    for g in allg.values(): g.pop("done", None)
    starts = sorted(set(m for s in sigs for m in range(s["t"] // 60 * 60 + 60, min(s["t"] + B.W + 60, tmax, t_to), 60)))
    for now in starts:
        live = {k: g for k, g in allg.items() if g["t"] <= now and not (g.get("done") and not g.get("accts")) and now <= g["t"] + B.W + 60}
        if not live: continue
        i = np.searchsorted(t1, now - 60, side="right") - 1
        if i < 0 or now - int(t1[i]) > 3600: continue        # market closed / no data
        px = float(FAST["m1"][4][i])
        b5 = fast_arr("m5", now, 300, 6 * 86400); b15 = fast_arr("m15", now, 900, 12 * 86400); b1 = fast_arr("m1", now, 60, B.W + 3600 + 60)
        B.ST["sigs"] = live; B.process(now, px, b5, b15, b1, news=False)
    return allg
def simulate(g):
    """Outcome on M1: fill (market at placement / limit touch), legs TP1 & TP2 with BE on leg 2 after TP1; SL first if same bar. R per signal (avg of legs)."""
    lv = g.get("levels") or {}
    if not lv: return None
    t, o, h, l, c = FAST["m1"]; sd = g["sd"]; pt = g["placed_t"]; i = np.searchsorted(t, pt)
    ent = None
    if lv.get("otype") == "MARKET": ent = lv.get("_px") or lv["limit"]; fi = i
    else:
        for fi in range(i, min(len(t), i + (g["t"] + B.W - pt) // 60 + 1)):
            if (sd == 1 and h[fi] >= lv["tp1"]) and B.TP1_CANCEL_FROM <= pt: return dict(res="cancel_tp1_before_fill", R=0.0)
            if (sd == 1 and l[fi] <= lv["limit"]) or (sd == -1 and h[fi] >= lv["limit"]): ent = lv["limit"]; break
        if ent is None: return dict(res="unfilled", R=0.0)
    sl = lv["sl"]; risk = abs(ent - sl); legs = {1: lv["tp1"], 2: lv["tp2"]}; out = {}; sl2 = sl
    for k in range(fi, min(len(t), fi + 1440)):
        for leg in (1, 2):
            if leg in out: continue
            s_ = sl if leg == 1 else sl2
            if (sd == 1 and l[k] <= s_) or (sd == -1 and h[k] >= s_): out[leg] = (s_ - ent) * sd / risk
            elif (sd == 1 and h[k] >= legs[leg]) or (sd == -1 and l[k] <= legs[leg]): out[leg] = (legs[leg] - ent) * sd / risk
        if 1 in out and out[1] > 0 and 2 not in out: sl2 = ent
        if len(out) == 2: break
    still = [leg for leg in (1, 2) if leg not in out]
    for leg in still: out[leg] = (c[min(len(c) - 1, fi + 1439)] - ent) * sd / risk
    if still and fi + 1440 > len(t): return dict(res="filled", open=True, entry=round(ent, 2), R=round((out[1] + out[2]) / 2, 3), R1=round(out[1], 3), R2=round(out[2], 3), risk=round(risk, 2))
    return dict(res="filled", entry=round(ent, 2), R=round((out[1] + out[2]) / 2, 3), R1=round(out[1], 3), R2=round(out[2], 3), risk=round(risk, 2))
if __name__ == "__main__":
    outp, f, tt = sys.argv[1], *[int(dt.datetime.fromisoformat(x).replace(tzinfo=dt.timezone.utc).timestamp()) for x in sys.argv[2:4]]
    load(); S = signals(f, tt)
    orig = B.process
    allg = run(S, tt + B.W + 120)
    rows = []
    for s in S:
        g = allg[s["sid"]]; lv = g.get("levels") or {}
        sim = simulate(g) if lv else None
        rows.append(dict(sid=s["sid"], posted=B.now_iso(s["t"]), side="BUY" if s["sd"] == 1 else "SELL", decision=g.get("done") or ("OPEN:" + str(g.get("last_wait"))), placed=g.get("placed"), sim=sim,
                         **{k: lv.get(k) for k in ("otype", "choch_utc", "trigger_tf", "trigger_utc", "entry_ref", "zone_kind", "fvg_lo", "fvg_hi", "m15_fvg_lo", "m15_fvg_hi", "ob_lo", "ob_hi", "limit", "sl", "tp1", "tp2", "eq")}))
    json.dump(rows, open(outp, "w"), indent=1, default=str)
    fl = [r for r in rows if r["sim"] and r["sim"]["res"] == "filled"]
    print("mode=%s signals=%d placed=%d filled=%d wins=%d sumR=%.2f avgR=%.3f" % (B.ENTRY_MODE, len(rows), sum(1 for r in rows if r["placed"]), len(fl), sum(1 for r in fl if r["sim"]["R"] > 0), sum(r["sim"]["R"] for r in fl), (sum(r["sim"]["R"] for r in fl) / len(fl)) if fl else 0))
