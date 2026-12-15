"""Abutron Research Cycle: nightly hypothesis -> honest backtest -> strict gate -> demo-only promotion.

RESEARCH ONLY. This module reads price history and writes JSON. It imports nothing that can reach a broker,
sends no orders and never touches live accounts. Promotion means: a strategy is listed in promoted.json, from which
the demo-only plan publisher builds Research OS plans (DEMO runners only, same 85% floor / 2% sizing / once-per-plan).

Honesty rules (enforced in code):
* no lookahead: indicators use closed bars only; entry is the NEXT M5 bar's open after the signal bar closes;
* stop and target resolved on M5 bars; if a bar touches both, the STOP is taken; gaps through the stop fill at the open;
* every trade pays spread + commission + 2x slippage (entry and exit), per symbol, wider outside 07-20 UTC;
* the holdout (HOLDOUT_START onwards) is sealed: it is only evaluated for experiments that already passed the
  development walk-forward gate, and holdout numbers are never fed back into the hypothesis generator;
* one open position per strategy per symbol (mirrors once-per-plan, no stacking).
"""
from __future__ import annotations
import json, math, os, time, hashlib, random, datetime as dt
import numpy as np

SCHEMA = "abutron.research_cycle.v1"
SYMBOLS = ["XAUUSD", "GER40", "EURUSD", "GBPUSD", "AUDUSD", "NZDUSD", "US100", "US30", "US500", "XTIUSD", "BTCUSD"]
DISPLAY = {"GER40": "DE40", "US100": "USTEC"}
HOLDOUT_START = int(dt.datetime(2025, 12, 1, tzinfo=dt.timezone.utc).timestamp())
N_FOLDS = 5
RISK = 0.02
# costs in price units: (peak spread 07-20 UTC, off-peak spread, round-turn commission, slippage per fill).
# BTCUSD uses fractions of price (relative). Assumed for IC Markets Raw / FP Markets Raw style accounts.
COSTS = {
    "XAUUSD": (0.12, 0.30, 0.07, 0.05, False), "EURUSD": (0.00002, 0.00006, 0.00007, 0.00002, False),
    "GBPUSD": (0.00004, 0.00010, 0.00007, 0.00002, False), "AUDUSD": (0.00003, 0.00008, 0.00007, 0.00002, False),
    "NZDUSD": (0.00006, 0.00012, 0.00007, 0.00002, False), "GER40": (1.2, 3.0, 0.0, 0.5, False),
    "US100": (1.5, 3.5, 0.0, 1.0, False), "US30": (2.0, 5.0, 0.0, 1.5, False), "US500": (0.5, 1.0, 0.0, 0.25, False),
    "XTIUSD": (0.03, 0.06, 0.0, 0.01, False), "BTCUSD": (0.0004, 0.0006, 0.0, 0.0001, True),
}
TF = {"M5": 300, "M15": 900, "H1": 3600, "H4": 14400}

# ----------------------------------------------------------------------------------------------- data
def resample(t, a, sec):
    k = t // sec
    idx = np.r_[0, np.flatnonzero(np.diff(k)) + 1]
    o = a[idx, 0]; c = a[np.r_[idx[1:] - 1, len(t) - 1], 3]
    h = np.maximum.reduceat(a[:, 1], idx); l = np.minimum.reduceat(a[:, 2], idx)
    return k[idx] * sec, np.stack([o, h, l, c], 1)

def load_symbol(hist_dir, live_dirs, sym):
    """M5 bars: history (M1 -> M5) + broker M5 archive appended after the history tail. Returns t, ohlc, info."""
    info = {"symbol": sym}
    p = os.path.join(hist_dir, f"m5_{sym}.npz")
    if not os.path.exists(p):
        info.update(status="MISSING"); return None, None, info
    d = np.load(p); t = d["t"].astype(np.int64); a = d["a"].astype(float)
    info.update(hist_from=int(t[0]), hist_to=int(t[-1]), hist_bars=int(len(t)))
    live_rows = []
    cache = os.path.join(hist_dir, f"live_m5_{sym}.npz")   # broker M5 bars kept from earlier nights
    if os.path.exists(cache):
        cd = np.load(cache)
        live_rows += [(int(x), *map(float, y)) for x, y in zip(cd["t"], cd["a"])]
    for ld in live_dirs:  # IC first (traded), FP fills gaps
        f = os.path.join(ld, f"{sym}-M5.csv")
        try:
            for line in open(f):
                x = line.strip().split(",")
                if len(x) >= 5: live_rows.append((int(x[0]), *map(float, x[1:5])))
        except OSError:
            continue
    added = 0
    if live_rows:
        lr = {}
        for r in live_rows: lr.setdefault(r[0], r)
        lt = np.array(sorted(k for k in lr if k > t[-1]), np.int64)
        if len(lt):
            la = np.array([lr[k][1:] for k in lt]); t = np.r_[t, lt]; a = np.r_[a, la]; added = len(lt)
    try:   # feed guard (David 11 Dec 2026 12:11 SAST): stale / repeated bars never reach the cache or the backtests
        import feed_guard as G
        if G.off(): G = None
    except ImportError:
        G = None
    if G is not None:
        bad = G.stale_mask(t, a, sym); t, a = t[~bad], a[~bad]; info["stale_dropped"] = int(bad.sum())
    info.update(live_bars_appended=added, to=int(t[-1]), status="OK")
    if added:
        m = t > info["hist_to"]
        try:
            np.savez(cache + ".tmp.npz", t=t[m], a=a[m]); os.replace(cache + ".tmp.npz", cache)
        except OSError:
            pass
    if G is not None:   # merge broker-history backfill where bars are missing, report remaining gaps
        t, a, gi = G.clean(t, a, sym, hist_dir, fill=True)
        info.update(backfilled=gi["backfilled"], gaps=[list(g) for g in gi["gaps"]]); G.status(sym, gi, "engine")
    return t, a, info

# ----------------------------------------------------------------------------------------------- indicators
def ema(x, n):
    out = np.empty_like(x); k = 2.0 / (n + 1); v = x[0]
    for i in range(len(x)):
        v += k * (x[i] - v); out[i] = v
    return out

def sma(x, n):
    c = np.cumsum(np.r_[0.0, x]); out = np.full(len(x), np.nan)
    if len(x) >= n: out[n - 1:] = (c[n:] - c[:-n]) / n
    return out

def tr(b):
    pc = np.r_[b[0, 3], b[:-1, 3]]
    return np.maximum(b[:, 1] - b[:, 2], np.maximum(abs(b[:, 1] - pc), abs(b[:, 2] - pc)))

def atr(b, n=14): return sma(tr(b), n)

def rolling(x, n, fn):
    out = np.full(len(x), np.nan)
    if len(x) >= n:
        w = np.lib.stride_tricks.sliding_window_view(x, n); out[n - 1:] = fn(w, axis=1)
    return out

def rsi(c, n=14):  # Cutler RSI (SMA of gains/losses)
    d = np.r_[0.0, np.diff(c)]; g = sma(np.maximum(d, 0), n); l = sma(np.maximum(-d, 0), n)
    return 100 - 100 / (1 + g / np.where(l == 0, 1e-12, l))

def shift(x, k=1):
    out = np.full(len(x), np.nan); out[k:] = x[:-k]; return out

# ----------------------------------------------------------------------------------------------- strategies
# Each returns (side[int8], stop_dist[float], rr[float]) aligned to the TF bars; signal known at that bar's CLOSE.
def s_ema_cross(b, p):
    c = b[:, 3]; f, s = ema(c, p["fast"]), ema(c, p["slow"]); a = atr(b)
    up = (f > s) & (shift(f) <= shift(s)); dn = (f < s) & (shift(f) >= shift(s))
    if p.get("trend"):  # optional slow trend filter
        e = ema(c, p["trend"]); up &= c > e; dn &= c < e
    return _pack(up, dn, p["atr_k"] * a, p["rr"])

def s_ema_pullback(b, p):
    c = b[:, 3]; f, s = ema(c, p["fast"]), ema(c, p["slow"]); a = atr(b)
    up = (f > s) & (b[:, 2] <= f) & (c > f) & (shift(c) > shift(f) - 0 * a)
    dn = (f < s) & (b[:, 1] >= f) & (c < f) & (shift(c) < shift(f))
    return _pack(up, dn, p["atr_k"] * a, p["rr"])

def s_donchian(b, p):
    n = p["n"]; c = b[:, 3]; a = atr(b)
    hh = shift(rolling(b[:, 1], n, np.max)); ll = shift(rolling(b[:, 2], n, np.min))
    up = (c > hh) & (shift(c) <= shift(hh)); dn = (c < ll) & (shift(c) >= shift(ll))
    if p.get("trend"):
        e = ema(c, p["trend"]); up &= c > e; dn &= c < e
    return _pack(up, dn, p["atr_k"] * a, p["rr"])

def s_meanrev(b, p):
    c = b[:, 3]; n = p["n"]; m = sma(c, n); sd = rolling(c, n, np.std); a = atr(b); r = rsi(c, p.get("rsi_n", 14))
    up = (c < m - p["z"] * sd) & (r < p["rsi_lo"]); dn = (c > m + p["z"] * sd) & (r > 100 - p["rsi_lo"])
    return _pack(up, dn, p["atr_k"] * a, p["rr"])

def s_momentum(b, p):
    c = b[:, 3]; a = atr(b); n = p["n"]; roc = (c - shift(c, n)) / np.where(a > 0, a, np.nan)
    e = ema(c, p["trend"])
    up = (roc > p["thr"]) & (shift(roc) <= p["thr"]) & (c > e); dn = (roc < -p["thr"]) & (shift(roc) >= -p["thr"]) & (c < e)
    return _pack(up, dn, p["atr_k"] * a, p["rr"])

def _pack(up, dn, dist, rr):
    up = np.nan_to_num(up, nan=0).astype(bool); dn = np.nan_to_num(dn, nan=0).astype(bool)
    side = np.where(up, 1, np.where(dn, -1, 0)).astype(np.int8)
    dist = np.where(np.isfinite(dist) & (dist > 0), dist, 0.0); side[dist <= 0] = 0
    return side, dist, np.full(len(side), float(rr))

def s_session_range(t5, b5, p):
    """Asia range (rs..re UTC) breakout during [re, end) UTC on M5 closes; stop = range opposite side (capped by
    stop_atr x H1 ATR proxy) ; one trade per day. Works directly on M5 bars."""
    day = t5 // 86400; hr = (t5 % 86400) / 3600.0
    side = np.zeros(len(t5), np.int8); dist = np.zeros(len(t5)); a = atr(b5, 12 * 14) * math.sqrt(12)
    in_rng = (hr >= p["rs"]) & (hr < p["re"]); in_win = (hr >= p["re"]) & (hr < p["end"])
    ud = np.unique(day)
    starts = np.searchsorted(day, ud); ends = np.r_[starts[1:], len(day)]
    for s0, e0 in zip(starts, ends):
        r = np.flatnonzero(in_rng[s0:e0]) + s0
        if len(r) < 12: continue
        hi, lo = b5[r, 1].max(), b5[r, 2].min(); rng = hi - lo
        if rng <= 0: continue
        w = np.flatnonzero(in_win[s0:e0]) + s0
        for j in w:
            c = b5[j, 3]
            if c > hi + p["buf"] * rng: side[j] = 1; dist[j] = min(c - (lo + hi) / 2, p["cap"] * a[j]) if np.isfinite(a[j]) else c - (lo + hi) / 2; break
            if c < lo - p["buf"] * rng: side[j] = -1; dist[j] = min((lo + hi) / 2 - c, p["cap"] * a[j]) if np.isfinite(a[j]) else (lo + hi) / 2 - c; break
    side[dist <= 0] = 0
    return side, dist, np.full(len(side), float(p["rr"]))

def ros_baseline(t5, b5, p):
    """Replica of the live Research OS scanner+plan logic (scanner.py/plans.py), evaluated at every M15 close on
    CLOSED bars only: EMA20/EMA50 + EMA20 slope(5) per TF (M5,M15,H1,H4), weights .1/.2/.3/.4, BUY/SELL bias needs
    |score|>=0.4 and H4==H1 direction; confidence=min(1,|score|) (all TFs fresh in a backtest). Stop = most recent
    M15 fractal(2) swing +/-0.1 ATR15, clamped to [max(1 ATR15, 3 x spread), 3 ATR_H1], target 3R.
    An entry is taken on the first scan of each new bias episode with confidence >= conf_min (once per plan)."""
    W = {"M5": .1, "M15": .2, "H1": .3, "H4": .4}
    per = {}
    for tf in W:
        tt, bb = (t5, b5) if tf == "M5" else resample(t5, b5, TF[tf])
        c = bb[:, 3]; f = ema(c, 20); s = ema(c, 50); a = atr(bb, 14); a = np.where(a > 0, a, 1e-12)
        slope = (f - shift(f, 5)) / a; spr = (f - s) / a
        d = np.where((c > f) & (f > s) & (slope > 0), 1, np.where((c < f) & (f < s) & (slope < 0), -1, 0))
        n = np.arange(len(c)); d = np.where(n >= 54, d, 0)
        strength = np.where(d != 0, np.minimum(1.0, abs(spr) / 2.0), 0.0)
        per[tf] = (tt + TF[tf], d, strength, bb, a)   # value known at bar CLOSE time
    t15c, _, _, b15, a15 = per["M15"]
    # fractal swing on M15: confirmed 2 bars after the pivot
    lo, hi = b15[:, 2], b15[:, 1]
    flo = np.full(len(lo), np.nan); fhi = np.full(len(hi), np.nan)
    if len(lo) > 5:
        wl = np.lib.stride_tricks.sliding_window_view(lo, 5); wh = np.lib.stride_tricks.sliding_window_view(hi, 5)
        il = np.flatnonzero(wl[:, 2] == wl.min(1)) + 2; ih = np.flatnonzero(wh[:, 2] == wh.max(1)) + 2
        flo[np.minimum(il + 2, len(lo) - 1)] = lo[il]; fhi[np.minimum(ih + 2, len(hi) - 1)] = hi[ih]
    def ffill_with_age(x):
        idx = np.where(np.isfinite(x), np.arange(len(x)), -1); idx = np.maximum.accumulate(idx)
        v = np.where(idx >= 0, x[np.maximum(idx, 0)], np.nan); return v, np.arange(len(x)) - idx
    swl, agel = ffill_with_age(flo); swh, ageh = ffill_with_age(fhi)
    swl[agel > 38] = np.nan; swh[ageh > 38] = np.nan
    th1, _, _, _, ah1 = per["H1"]
    score = np.zeros(len(t15c)); dirs = {}
    for tf, w in W.items():
        tc, d, st, _, _ = per[tf]
        j = np.searchsorted(tc, t15c, side="right") - 1; ok = j >= 0
        dd = np.where(ok, d[np.maximum(j, 0)], 0); ss = np.where(ok, st[np.maximum(j, 0)], 0)
        score += w * dd * (0.5 + 0.5 * ss); dirs[tf] = dd
    conf = np.minimum(1.0, abs(score))
    sig = np.where((score >= 0.4) & (dirs["H4"] == 1) & (dirs["H1"] == 1), 1, np.where((score <= -0.4) & (dirs["H4"] == -1) & (dirs["H1"] == -1), -1, 0))
    jh = np.searchsorted(th1, t15c, side="right") - 1; ah = np.where(jh >= 0, ah1[np.maximum(jh, 0)], np.nan)
    sp = COSTS_SPREAD_HINT.get(p["_sym"], 0.0)
    side = np.zeros(len(t15c), np.int8); dist = np.zeros(len(t15c)); prev = 0; taken = False
    c15 = b15[:, 3]; cmin = p["conf_min"]
    for i in range(len(t15c)):
        s = sig[i]
        if s != prev: taken = False          # new bias episode
        prev = s
        if s == 0 or taken or conf[i] < cmin: continue
        e = c15[i]; buf = 0.1 * a15[i]
        sw = swl[i] if s == 1 else swh[i]
        raw = (e - (sw - buf)) if s == 1 else ((sw + buf) - e)
        dd = raw if (np.isfinite(raw) and raw > 0) else 1.5 * a15[i]
        dd = max(dd, max(1.0 * a15[i], 3 * sp))
        if np.isfinite(ah[i]): dd = min(dd, 3.0 * ah[i])
        side[i] = s; dist[i] = dd; taken = True
    return t15c - TF["M15"], side, dist, np.full(len(side), 3.0), conf

COSTS_SPREAD_HINT = {k: v[0] * (60000 if v[4] else 1) for k, v in COSTS.items()}

FAMILIES = {
    "ema_cross": {"fn": s_ema_cross, "grid": {"tf": ["M15", "H1", "H4"], "fast": [9, 20, 34], "slow": [50, 100, 200], "trend": [0, 200], "atr_k": [1.5, 2.5], "rr": [1.5, 2.0, 3.0], "hold_h": [48]}},
    "ema_pullback": {"fn": s_ema_pullback, "grid": {"tf": ["M15", "H1"], "fast": [20, 34], "slow": [100, 200], "atr_k": [1.0, 1.5, 2.0], "rr": [1.5, 2.0, 3.0], "hold_h": [24, 48]}},
    "donchian_breakout": {"fn": s_donchian, "grid": {"tf": ["M15", "H1", "H4"], "n": [20, 55, 100], "trend": [0, 200], "atr_k": [1.5, 2.0, 3.0], "rr": [2.0, 3.0], "hold_h": [48, 120]}},
    "mean_reversion": {"fn": s_meanrev, "grid": {"tf": ["M15", "H1"], "n": [20, 50], "z": [2.0, 2.5, 3.0], "rsi_lo": [20, 25, 30], "atr_k": [1.0, 1.5, 2.0], "rr": [0.75, 1.0, 1.5], "hold_h": [12, 24]}},
    "momentum": {"fn": s_momentum, "grid": {"tf": ["M15", "H1"], "n": [12, 24, 48], "thr": [1.5, 2.5, 4.0], "trend": [100, 200], "atr_k": [1.5, 2.5], "rr": [1.5, 2.0, 3.0], "hold_h": [24, 48]}},
    "session_range": {"fn": None, "grid": {"rs": [0], "re": [6, 7], "end": [10, 12, 15], "buf": [0.0, 0.1, 0.25], "cap": [1.0, 2.0], "rr": [1.0, 1.5, 2.0, 3.0], "hold_h": [8, 24]}},
    "ros_baseline": {"fn": None, "grid": {"conf_min": [0.45, 0.60, 0.85], "hold_h": [48]}},
}

def hyp_id(family, params):
    s = family + json.dumps(params, sort_keys=True)
    return family + "-" + hashlib.sha1(s.encode()).hexdigest()[:8]

# ----------------------------------------------------------------------------------------------- backtest
def cost_price(sym, ts, price):
    pk, op, com, slip, rel = COSTS[sym]
    h = (ts // 3600) % 24; spr = pk if 7 <= h < 20 else op
    c = spr + com + 2 * slip
    return c * price if rel else c

def simulate(sym, t5, b5, sig_t_close, side, dist, rr, hold_h):
    """sig_t_close: time at which each signal is known (TF bar close). Entry: open of first M5 bar with t >= that."""
    o, h, l, c = b5[:, 0], b5[:, 1], b5[:, 2], b5[:, 3]
    nz = np.flatnonzero(side != 0)
    if not len(nz): return []
    ent = np.searchsorted(t5, sig_t_close[nz], side="left")
    trades = []; busy_until = -1
    H = int(hold_h * 12)
    for k, i in enumerate(nz):
        e = ent[k]
        if e >= len(t5) or e <= busy_until: continue
        if t5[e] - sig_t_close[i] > 3 * 3600: continue  # market closed / data gap: plan expired
        s = int(side[i]); d = float(dist[i]); entry = o[e]
        if d <= 0 or not np.isfinite(d): continue
        cost = cost_price(sym, t5[e], entry)
        if cost >= 0.5 * d: continue  # stop too tight for costs: not tradeable (mirrors min-stop rule)
        sl = entry - s * d; tp = entry + s * rr[i] * d
        end = min(len(t5), e + H)
        hh, ll, oo = h[e:end], l[e:end], o[e:end]
        if s == 1: hit_sl = ll <= sl; hit_tp = hh >= tp
        else: hit_sl = hh >= sl; hit_tp = ll <= tp
        isl = np.argmax(hit_sl) if hit_sl.any() else 10**9; itp = np.argmax(hit_tp) if hit_tp.any() else 10**9
        if isl == 10**9 and itp == 10**9:
            j = end - 1; px = c[j]; res = "TIME"
        elif isl <= itp:
            j = e + isl; gap = (oo[isl] < sl) if s == 1 else (oo[isl] > sl)
            px = oo[isl] if gap and isl > 0 else sl; res = "SL"
        else:
            j = e + itp; px = tp; res = "TP"
        gross = s * (px - entry) / d
        net = gross - cost / d
        trades.append((int(t5[e]), int(t5[j]) + 300, s, round(float(net), 4), res, round(float(gross), 4)))
        busy_until = j
    return trades

def stats(trades, t0=None, t1=None, curve=False):
    n = len(trades)
    if n == 0:
        return {"trades": 0, "win_rate": None, "avg_r": None, "total_r": 0.0, "profit_factor": None, "sharpe": None, "max_dd_pct": 0.0}
    R = np.array([x[3] for x in trades]); ex = np.array([x[1] for x in trades])
    o = np.argsort(ex, kind="stable"); R = R[o]; ex = ex[o]
    pos = R[R > 0].sum(); neg = -R[R < 0].sum()
    eq = np.cumprod(1 + RISK * R); peak = np.maximum.accumulate(np.r_[1.0, eq])[1:]
    dd = float(((peak - eq) / peak).max()) * 100
    t0 = t0 if t0 is not None else int(trades[0][0]); t1 = t1 if t1 is not None else int(ex[-1])
    ndays = max(1, int((t1 - t0) / 86400 * 5 / 7))
    daily = {}
    for r, x in zip(R, ex): daily[x // 86400] = daily.get(x // 86400, 0.0) + RISK * r
    v = np.array(list(daily.values()) + [0.0] * max(0, ndays - len(daily)))
    sh = float(v.mean() / v.std() * math.sqrt(252)) if v.std() > 0 else None
    out = {"trades": n, "win_rate": round(float((R > 0).mean()), 4), "avg_r": round(float(R.mean()), 4), "total_r": round(float(R.sum()), 2),
           "profit_factor": round(float(pos / neg), 3) if neg > 0 else None, "sharpe": round(sh, 2) if sh is not None else None,
           "max_dd_pct": round(dd, 2), "return_pct_2pct_risk": round(float(eq[-1] - 1) * 100, 2)}
    if curve:
        step = max(1, n // 150); pts = [[int(ex[i]), round(float(eq[i]), 4)] for i in range(0, n, step)]
        if pts[-1][0] != int(ex[-1]): pts.append([int(ex[-1]), round(float(eq[-1]), 4)])
        out["equity"] = [[int(t0), 1.0]] + pts
    return out

def wilson_lower(p, n, z=1.96):
    if not n: return 0.0
    d = 1 + z * z / n; c = p + z * z / (2 * n); m = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (c - m) / d)

# ----------------------------------------------------------------------------------------------- gate
GATE = {"dev_min_trades": 100, "dev_min_pf": 1.10, "fold_min_positive": 3, "ho_min_trades": 100, "ho_min_pf": 1.20, "ho_max_dd_pct": 15.0}

def run_experiment(sym, data, family, params):
    t5, b5 = data["t"], data["b"]
    if family.startswith("mtf_"):  # ros-mtf (David t591u 10 Dec 2026): H4 direction / H1 confirmation / M15 entry
        import mtf as _mtf
        return _mtf.run(sym, t5, b5, family, params)
    if family == "ros_baseline":
        tc_open, side, dist, rr, _ = ros_baseline(t5, b5, dict(params, _sym=sym))
        sig_close = tc_open + TF["M15"]
    elif family == "session_range":
        side, dist, rr = s_session_range(t5, b5, params); sig_close = t5 + 300
    else:
        tf = params["tf"]; key = ("rs", tf)
        if key not in data: data[key] = resample(t5, b5, TF[tf])
        tt, bb = data[key]
        side, dist, rr = FAMILIES[family]["fn"](bb, params); sig_close = tt + TF[tf]
    return simulate(sym, t5, b5, sig_close, side, dist, rr, params["hold_h"])

def evaluate(sym, trades, dev_t0, ho_t0, t_end):
    dev = [x for x in trades if x[0] < ho_t0 and x[1] <= ho_t0]
    ho = [x for x in trades if x[0] >= ho_t0]
    edges = np.linspace(dev_t0, ho_t0, N_FOLDS + 1).astype(np.int64)
    folds = []
    for a, b in zip(edges[:-1], edges[1:]):
        ft = [x for x in dev if a <= x[0] < b]
        R = [x[3] for x in ft]
        folds.append({"from": int(a), "to": int(b), "trades": len(ft), "total_r": round(float(sum(R)), 2), "avg_r": round(float(np.mean(R)), 4) if R else None})
    ds = stats(dev, dev_t0, ho_t0)
    reasons = []
    if ds["trades"] < GATE["dev_min_trades"]: reasons.append(f"DEV_TRADES_{ds['trades']}_LT_{GATE['dev_min_trades']}")
    if (ds["total_r"] or 0) <= 0: reasons.append("DEV_NEGATIVE_AFTER_COSTS")
    elif (ds["profit_factor"] or 0) < GATE["dev_min_pf"]: reasons.append(f"DEV_PF_{ds['profit_factor']}_LT_{GATE['dev_min_pf']}")
    pos_folds = sum(1 for f in folds if f["trades"] and f["total_r"] > 0)
    if pos_folds < GATE["fold_min_positive"]: reasons.append(f"WF_UNSTABLE_{pos_folds}_OF_{N_FOLDS}_FOLDS_POSITIVE")
    out = {"dev": ds, "folds": folds, "folds_positive": pos_folds, "holdout": None, "holdout_opened": False}
    if reasons:
        out.update(status="rejected", stage="development", reasons=reasons); return out
    hs = stats(ho, ho_t0, t_end, curve=True); out.update(holdout=hs, holdout_opened=True)
    if hs["trades"] < GATE["ho_min_trades"]: reasons.append(f"HOLDOUT_TRADES_{hs['trades']}_LT_{GATE['ho_min_trades']}")
    if (hs["total_r"] or 0) <= 0: reasons.append("HOLDOUT_NEGATIVE_AFTER_COSTS")
    if (hs["profit_factor"] or 0) <= GATE["ho_min_pf"]: reasons.append(f"HOLDOUT_PF_{hs['profit_factor']}_LE_{GATE['ho_min_pf']}")
    if hs["max_dd_pct"] >= GATE["ho_max_dd_pct"]: reasons.append(f"HOLDOUT_DD_{hs['max_dd_pct']}PCT_GE_15")
    if reasons:
        only_count = all(r.startswith("HOLDOUT_TRADES") for r in reasons)
        out.update(status="validating" if only_count else "rejected", stage="holdout", reasons=reasons); return out
    out.update(status="passed", stage="holdout", reasons=["ALL_GATES_PASSED"])
    return out

# ros-mtf (David t591u 10 Dec 2026 23:46 SAST): register the multi-timeframe families (mtf.py). Additive; a failed
# import leaves every existing family unchanged.
try:
    import mtf as _mtf_reg
    FAMILIES.update(_mtf_reg.FAMILIES_MTF)
except Exception:  # noqa: BLE001
    pass
