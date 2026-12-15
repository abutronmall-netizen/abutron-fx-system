"""Feed guard for every M5 bar loader (David 11 Dec 2026 12:08/12:11 SAST: "FIX ALL DATA FEED GAPS AND THE TREND LINE").

Pure numpy, deterministic, no network. Used by engine.load_symbol, mtf_backtest.load (and so ros_learner / ros_fixes),
lineup_signals.m5_series (and pullback / bounce / shadow writers) and mtf_signals.m5_series.

1. STALE / REPEATED bars are dropped:
   * any bar inside the weekend close (Fri >= 22:00 UTC .. Sun < 20:00 UTC) for non-24/7 symbols;
   * runs of >= 6 flat bars (O=H=L=C) repeating the same price;
   * runs of >= 6 bars that are exact copies of the bars 1 h or 2 h earlier (a broker-time offset slip re-stamps old bars;
     this is what put Friday 4 Dec bars into Fri 22:00 .. Sat 11:50 UTC in the IC/FP archives and the live cache).
2. GAPS: history/backfill_m5_<SYM>.npz (built from broker MT5 history, see feed_backfill.py) is merged in where a bar is missing
   (real bars always win), then any remaining hole with > 8 h of missing trading time is reported (gaps()) and written to
   <state>/feed-guard/<SYM>.json by status() so it is visible instead of silently bending EMAs.
Kill switch: RC_FEED_GUARD_OFF=1 (loaders then behave exactly as before).
"""
from __future__ import annotations
import os, json, time
import numpy as np

CRYPTO = {"BTCUSD", "ETHUSD"}
MIN_RUN = 6
GAP_MISSING_S = 8 * 3600          # holiday early closes are < 7 h; real feed holes are days
STATE = os.environ.get("RC_STATE", "/var/lib/abutron-research-cycle")

def off(): return os.environ.get("RC_FEED_GUARD_OFF") == "1"

def weekend_mask(t, sym):
    t = np.asarray(t, np.int64)
    if sym in CRYPTO or not len(t): return np.zeros(len(t), bool)
    wd = ((t // 86400) + 3) % 7          # 0 = Monday (1970-01-01 was a Thursday)
    h = (t % 86400) / 3600.0
    return ((wd == 4) & (h >= 22.0)) | (wd == 5) | ((wd == 6) & (h < 20.0))

def _runs(flag, n=MIN_RUN):
    """mask of positions that belong to runs of >= n consecutive True."""
    out = np.zeros(len(flag), bool)
    if not len(flag): return out
    f = np.r_[False, flag, False].astype(np.int8); d = np.diff(f)
    st = np.flatnonzero(d == 1); en = np.flatnonzero(d == -1)
    for s, e in zip(st, en):
        if e - s >= n: out[s:e] = True
    return out

def stale_mask(t, a, sym, step=300):
    t = np.asarray(t, np.int64); a = np.asarray(a, float).reshape(-1, 4)
    bad = weekend_mask(t, sym)
    if len(t) < 2: return bad
    flat = (a[:, 1] == a[:, 2])
    rep = np.r_[False, flat[1:] & flat[:-1] & (a[1:, 3] == a[:-1, 3])]
    mr = max(MIN_RUN, 1800 // int(step))          # 30 minutes of repeated flat bars, whatever the bar size
    bad |= _runs(rep | np.r_[rep[1:], False] & flat, mr)
    for sh in (3600, 7200):
        j = np.searchsorted(t, t - sh)
        ok = (j < len(t)) & (t[np.minimum(j, len(t) - 1)] == t - sh)
        same = np.zeros(len(t), bool)
        jj = np.minimum(j, len(t) - 1)
        same[ok] = np.all(a[ok] == a[jj[ok]], 1)
        bad |= _runs(same, mr)
    return bad

def closed_mask(t, sym):
    """strict weekly close used only for gap counting: Fri >= 21:00 .. Sun < 23:00 UTC (covers summer and winter sessions)."""
    t = np.asarray(t, np.int64)
    if sym in CRYPTO or not len(t): return np.zeros(len(t), bool)
    wd = ((t // 86400) + 3) % 7; h = (t % 86400) / 3600.0
    m = ((wd == 4) & (h >= 21.0)) | (wd == 5) | ((wd == 6) & (h < 23.0))
    return m | np.isin(t // 86400, _holidays(t))

def _easter(y):
    """Gregorian Easter Sunday (anonymous Gregorian algorithm)."""
    import datetime as _dt
    a = y % 19; b, c = divmod(y, 100); d, e = divmod(b, 4); f = (b + 8) // 25; g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30; i, k = divmod(c, 4); l = (32 + 2 * e + 2 * i - h - k) % 7; m = (a + 11 * h + 22 * l) // 451
    mo, da = divmod(h + l - 7 * m + 114, 31)
    return _dt.date(y, mo, da + 1)

def _holidays(t):
    """day numbers (unix days) of full-day market closures: 25 Dec, 1 Jan, Good Friday (and the evening before them)."""
    import datetime as _dt
    if not len(t): return np.zeros(0, np.int64)
    out = []
    for y in range(int(_dt.datetime.fromtimestamp(int(t.min()), _dt.timezone.utc).year) - 1, int(_dt.datetime.fromtimestamp(int(t.max()), _dt.timezone.utc).year) + 2):
        for d in (_dt.date(y, 12, 24), _dt.date(y, 12, 25), _dt.date(y, 12, 26), _dt.date(y, 12, 31), _dt.date(y, 1, 1), _dt.date(y, 1, 2), _dt.date(y, 7, 4), _dt.date(2025, 1, 9), _easter(y) - _dt.timedelta(days=3), _easter(y) - _dt.timedelta(days=2)):
            out.append((d - _dt.date(1970, 1, 1)).days)
    return np.array(out, np.int64)

def gaps(t, sym, missing_s=GAP_MISSING_S):
    """[(last_bar_t, next_bar_t, missing_trading_bars)] for holes with > missing_s of missing (non-weekend) M5 time."""
    t = np.asarray(t, np.int64); out = []
    for i in np.flatnonzero(np.diff(t) > missing_s):
        s = np.arange(t[i] + 300, t[i + 1], 300, dtype=np.int64)
        miss = int((~closed_mask(s, sym)).sum())
        if miss * 300 > missing_s: out.append((int(t[i]), int(t[i + 1]), miss))
    return out

ROLLOVER_RANGE_X = 4.0      # the pseudo bar's range is ~5-50x the median bar range; real bars at that minute are normal

def rollover_artifact_mask(t, a, sym=None):
    """True for the fake bar the IC terminal history stores at the start of the daily break (broker 00:00 = 22:00 UTC in winter,
    21:00 UTC in summer): it is followed by a break of >= 30 min and its high/low span the whole rollover. Found 11 Dec 2026 13:50 SAST.
    Real bars at that minute continue within 5 min, and real isolated bars there (holidays, early closes) have a normal range."""
    t = np.asarray(t, np.int64); a = np.asarray(a, float).reshape(-1, 4)
    if len(t) < 3: return np.zeros(len(t), bool)
    hr = (t % 86400) // 3600; mi = (t % 3600) // 60
    nxt = np.r_[t[1:] - t[:-1], 10 ** 9]
    rng = a[:, 1] - a[:, 2]; med = float(np.median(rng))
    if not med > 0: return np.zeros(len(t), bool)
    return ((hr == 21) | (hr == 22)) & (mi == 0) & (nxt >= 1800) & (rng > ROLLOVER_RANGE_X * med)

def backfill(sym, hist_dir=None):
    p = os.path.join(hist_dir or os.path.join(STATE, "history"), "backfill_m5_%s.npz" % sym)
    try:
        d = np.load(p); return d["t"].astype(np.int64), d["a"].astype(float).reshape(-1, 4), d["src"].astype(np.int8)
    except (OSError, KeyError, ValueError):
        return np.zeros(0, np.int64), np.zeros((0, 4)), np.zeros(0, np.int8)

def clean(t, a, sym, hist_dir=None, fill=True, t0=None):
    """-> (t, a, info). Drops stale/repeated bars, then merges backfill rows where no real bar exists."""
    t = np.asarray(t, np.int64); a = np.asarray(a, float).reshape(-1, 4)
    if off(): return t, a, {"guard": "OFF"}
    bad = stale_mask(t, a, sym); t, a = t[~bad], a[~bad]
    info = {"stale_dropped": int(bad.sum()), "backfilled": 0}
    if fill:
        bt, ba, bs = backfill(sym, hist_dir)
        if len(bt) and len(t):
            m = (bt > t[0]) & (bt < t[-1]) & ~np.isin(bt, t)
            if t0 is not None: m &= bt >= t0
            if m.any():
                tt = np.r_[t, bt[m]]; aa = np.r_[a, ba[m]]; o = np.argsort(tt, kind="stable")
                t, a = tt[o], aa[o]; info["backfilled"] = int(m.sum())
    rb = rollover_artifact_mask(t, a, sym); info["rollover_artifacts_dropped"] = int(rb.sum()); t, a = t[~rb], a[~rb]   # after the merge: the fake bar comes from the backfill
    info["gaps"] = gaps(t, sym)
    return t, a, info

def clean_rows(rows, sym, hist_dir=None, t0=None):
    """dict {t: (o,h,l,c)} -> dict, same rules (for the plan writers' row merges)."""
    if off() or not rows: return rows
    ks = np.array(sorted(rows), np.int64); a = np.array([rows[k] for k in ks], float).reshape(-1, 4)
    t2, a2, _ = clean(ks, a, sym, hist_dir, True, t0)
    return {int(k): tuple(map(float, v)) for k, v in zip(t2, a2)}

def status(sym, info, where):
    """best effort, never raises (status files are monitoring only)."""
    try:
        d = os.environ.get("RC_FEED_GUARD_DIR") or os.path.join(os.environ.get("RC_STATE", STATE), "feed-guard"); os.makedirs(d, exist_ok=True)
        obj = {"symbol": sym, "where": where, "t": int(time.time()), "stale_dropped": info.get("stale_dropped"),
               "backfilled": info.get("backfilled"), "gaps": info.get("gaps", [])[-10:], "ok": not info.get("gaps")}
        tmp = os.path.join(d, ".%s.%s.tmp" % (sym, where)); open(tmp, "w").write(json.dumps(obj)); os.replace(tmp, os.path.join(d, "%s-%s.json" % (sym, where)))
    except Exception:
        pass


def fill_rows_from_h1(rows, h1_bars, sym, hist_dir=None, persist=True, now=None):
    """AUTO-BACKFILL from broker MT5 history: the IC terminal export carries 300 closed H1 bars (12.5 days). Any hole in the
    M5 rows with > 8 h of missing trading time gets one row per closed H1 bar (src 5) and, when persist=True, the rows are
    appended to history/backfill_m5_<SYM>.npz so the nightly research cycle sees them too."""
    if off() or not rows or not h1_bars: return rows
    ks = np.array(sorted(rows), np.int64); gp = gaps(ks, sym)
    if not gp: return rows
    now = now or time.time(); add = {}
    for b in h1_bars:
        t = int(getattr(b, "open_utc", 0) or 0)
        if t + 3600 > now: continue
        if any(g0 < t and t + 3600 <= g1 for g0, g1, _ in gp) and t not in rows and not closed_mask(np.array([t]), sym)[0]:
            add[t] = (float(b.open), float(b.high), float(b.low), float(b.close))
    if not add: return rows
    out = dict(rows); out.update(add)
    if persist:
        try:
            p = os.path.join(hist_dir or os.path.join(STATE, "history"), "backfill_m5_%s.npz" % sym)
            bt, ba, bs = backfill(sym, hist_dir)
            nt = np.array(sorted(k for k in add if k not in set(bt.tolist())), np.int64)
            if len(nt):
                t2 = np.r_[bt, nt]; a2 = np.r_[ba, np.array([add[int(k)] for k in nt], float).reshape(-1, 4)]; s2 = np.r_[bs, np.full(len(nt), 5, np.int8)]
                o = np.argsort(t2, kind="stable"); tmp = p + ".tmp.npz"
                np.savez(tmp, t=t2[o], a=a2[o], src=s2[o]); os.replace(tmp, p)
        except OSError:
            pass
    return out

SRC = {6: "IC Markets MT5 terminal history (history/<SYM>/<year>.hcc, M1; M5 built from it)",
       1: "FP Markets MT5 broker closed M5 (broker-closed-m5.sqlite3), basis-adjusted to IC",
       3: "Yahoo 1h shape anchored to IC Markets MT5 H4 closes, one row per hour",
       4: "IC Markets MT5 H4 bar (terminal export) as one row",
       5: "IC Markets MT5 H1 bar (terminal export) auto-backfill, one row per hour"}


# ---------------------------------------------------------------------------------------------- all timeframes M1 .. MN
TF_SEC = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800, "H1": 3600, "H4": 14400, "D1": 86400}

def _bucket(t, tf):
    t = np.asarray(t, np.int64)
    if tf in TF_SEC: return t // TF_SEC[tf]
    if tf == "W1":      # trading week: Sunday-evening open belongs to the new week (broker week = Mon 00:00 server time)
        return ((t + 7200) // 86400 + 3) // 7
    if tf == "MN":
        dd = (t.astype("datetime64[s]")).astype("datetime64[M]"); return dd.astype(np.int64)
    raise ValueError(tf)

def resample_tf(t, a, tf):
    """OHLC bars of any timeframe M1..MN from finer bars: -> (bucket_open_t, ohlc). MN buckets are calendar months (UTC)."""
    t = np.asarray(t, np.int64); a = np.asarray(a, float).reshape(-1, 4)
    k = _bucket(t, tf)
    idx = np.r_[0, np.flatnonzero(np.diff(k)) + 1]
    o = a[idx, 0]; c = a[np.r_[idx[1:] - 1, len(t) - 1], 3]
    op = (k[idx] * TF_SEC[tf]) if tf in TF_SEC else (t[idx])
    if tf == "MN": op = k[idx].astype("datetime64[M]").astype("datetime64[s]").astype(np.int64)
    if tf == "W1": op = t[idx]
    return op, np.stack([o, np.maximum.reduceat(a[:, 1], idx), np.minimum.reduceat(a[:, 2], idx), c], 1)

def continuity(t5, a5, sym, t_from, t_to):
    """Prove continuity of every timeframe resampled from M5 over [t_from, t_to): for each timeframe the trading buckets that
    have no bar at all (a bucket is expected when at least one of its M5 slots is outside the weekly close/holidays).
    -> {tf: (expected, present, missing_list)}; missing_list holds bucket start times. Also counts stale-run bars left."""
    t5 = np.asarray(t5, np.int64); out = {}
    slots = np.arange(t_from - t_from % 300, t_to, 300, dtype=np.int64)
    trade = slots[~closed_mask(slots, sym)]
    for tf in ("M5", "M15", "M30", "H1", "H4", "D1", "W1", "MN"):
        tt, _ = resample_tf(t5, np.ones((len(t5), 4)), tf) if len(t5) else (np.zeros(0, np.int64), None)
        exp = np.unique(_bucket(trade, tf)); have = np.unique(_bucket(t5[(t5 >= t_from) & (t5 < t_to)], tf))
        miss = np.setdiff1d(exp, have)
        if tf in TF_SEC: miss_t = (miss * TF_SEC[tf]).tolist()
        else: miss_t = miss.tolist()
        out[tf] = (int(len(exp)), int(len(exp) - len(miss)), miss_t)
    return out

def load_m1(sym, hist_dir=None):
    """M1 bars: HistData M1 history + backfill_m1 (IC terminal history), stale-free. -> (t, a, info)"""
    hd = hist_dir or os.path.join(STATE, "history")
    d = np.load(os.path.join(hd, "m1_%s.npz" % sym)); t = d["t"].astype(np.int64); a = d["a"].astype(float).reshape(-1, 4)
    info = {"m1_history": int(len(t)), "backfilled": 0}
    if off(): return t, a, info
    try:
        b = np.load(os.path.join(hd, "backfill_m1_%s.npz" % sym)); bt = b["t"].astype(np.int64); ba = b["a"].astype(float).reshape(-1, 4)
        m = ~np.isin(bt, t)
        if m.any():
            tt = np.r_[t, bt[m]]; aa = np.r_[a, ba[m]]; o = np.argsort(tt, kind="stable"); t, a = tt[o], aa[o]; info["backfilled"] = int(m.sum())
    except (OSError, KeyError, ValueError):
        pass
    bad = stale_mask(t, a, sym, step=60); info["stale_dropped"] = int(bad.sum()); t, a = t[~bad], a[~bad]
    rb = rollover_artifact_mask(t, a, sym); info["rollover_artifacts_dropped"] = int(rb.sum()); t, a = t[~rb], a[~rb]
    info["gaps"] = gaps(t, sym); return t, a, info
