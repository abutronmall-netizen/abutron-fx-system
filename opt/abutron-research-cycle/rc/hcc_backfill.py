"""Broker-history backfill from the IC Markets MT5 terminals' own history files (read-only).
David 11 Dec 2026 12:48 SAST: "MAKE SURE ALL TIME FRAME DATA FEED HAVE NO GAPS FROM 1M TO M".

Each IC terminal keeps <bases>/<server>/history/<SYMBOL>/<YEAR>.hcc = every M1 bar the terminal has downloaded for that year
(fixed 60-byte records: int64 time, 4 x float64 OHLC, int64 tick volume, int32 spread, int64 real volume; time = BROKER server time
= UTC+2 in winter, UTC+3 from the Sunday US daylight time starts to the Sunday it ends). This module only READS those files.

  parse_hcc(path)                 -> (t_broker, ohlc)       robust scan (no header decoding needed)
  to_utc(t_broker)                -> t_utc
  build(sym, ...)                 -> writes <history>/backfill_m1_<SYM>.npz and merges M5 rows into backfill_m5_<SYM>.npz
                                     (src 6 = IC Markets MT5 terminal history, M1 -> M5 aggregation; real bars always win in the loaders)
  main()                          -> all symbols; run by abutron-rc-feed-backfill.service every 30 min (root, read-only on terminals).
The M5/M15/M30/H1/H4/D1/W1/MN bars everywhere are resampled from M5 (engine.resample / feed_guard.resample_tf), so filling M1 + M5 fills them all.
Kill switch: RC_FEED_GUARD_OFF=1.
"""
from __future__ import annotations
import os, sys, glob, json, time, datetime as dt
sys.path.insert(0, "/opt/abutron-research-cycle/vendor"); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
import feed_guard as G

STATE = os.environ.get("RC_STATE", "/var/lib/abutron-research-cycle")
HIST = os.path.join(STATE, "history")
ARCH = os.environ.get("RC_ROS_BARS", "/var/lib/abutron-research-os/bars")
TERMS = os.environ.get("RC_IC_TERMINALS", "/var/lib/abutron-client-mt5-*/terminal/bases/ICMarketsSC-Demo/history")
IC_NAME = {"GER40": "DE40", "US100": "USTEC"}            # system symbol -> IC broker symbol
SYMS = ["XAUUSD", "EURUSD", "GBPUSD", "AUDUSD", "NZDUSD", "US100", "US500", "US30", "GER40", "BTCUSD", "XTIUSD"]
SRC_IC_TERMINAL = 6

def parse_hcc(path, lo=1.60e9, hi=1.95e9):
    raw = np.fromfile(path, dtype=np.uint8); n = len(raw); found = {}
    for sh in range(8):
        m = (n - sh) // 8 * 8
        if m < 128: continue
        q = raw[sh:sh + m].view("<i8")
        for c in np.flatnonzero((q > lo) & (q < hi) & (q % 60 == 0)):
            off = sh + int(c) * 8
            if off + 120 <= n: found[off] = int(q[c])
    rows = {}
    for off in sorted(found):
        nxt = found.get(off + 60)
        if nxt is None or nxt <= found[off]: continue
        v = np.frombuffer(raw[off + 8:off + 40].tobytes(), "<f8")
        if not np.all(np.isfinite(v)) or v.min() <= 0 or v[1] < v[2] - 1e-9 or v[1] < max(v[0], v[3]) - 1e-9 or v[2] > min(v[0], v[3]) + 1e-9: continue
        rows[found[off]] = v
    ts = np.array(sorted(rows), np.int64)
    return ts, (np.array([rows[k] for k in ts]).reshape(-1, 4) if len(ts) else np.zeros((0, 4)))

def _nth_sunday(y, mo, n):
    d = dt.date(y, mo, 1); d += dt.timedelta(days=(6 - d.weekday()) % 7 + 7 * (n - 1)); return d
def _utc(d, h): return int(dt.datetime(d.year, d.month, d.day, h, tzinfo=dt.timezone.utc).timestamp())

# broker offset: +3 h from the market open after US DST starts (2nd Sunday of March, 21:00 UTC) until the open after it ends
# (1st Sunday of November, 22:00 UTC), else +2 h (checked against the IC archive and the HistData M5 history).

def to_utc(tb):
    tb = np.asarray(tb, np.int64)
    if not len(tb): return tb
    u2 = tb - 7200; u3 = tb - 10800; out = u2.copy()
    y0 = dt.datetime.fromtimestamp(int(u3.min()), dt.timezone.utc).year; y1 = dt.datetime.fromtimestamp(int(u2.max()), dt.timezone.utc).year
    for y in range(y0, y1 + 1):
        s_ = _utc(_nth_sunday(y, 3, 2), 21); e_ = _utc(_nth_sunday(y, 11, 1), 22)
        out = np.where((u3 >= s_) & (u3 < e_), u3, out)
    return out

def drop_break_start(tb, a):
    """The terminal history holds one pseudo bar at the start of the daily break (broker 00:00 = 22:00 UTC winter / 21:00 UTC summer, next real bar >= 30 min
    later) whose high/low span the whole rollover (~20x a normal range). Found 11 Dec 2026 13:50 SAST; it is not a tradable price, so drop it."""
    tb = np.asarray(tb, np.int64)
    if not len(tb): return tb, a
    bad = (tb % 86400 == 0) & (np.r_[np.diff(tb), 10 ** 9] >= 1800)
    return tb[~bad], a[~bad]

def terminal_files(ic_sym):
    out = []
    for h in sorted(glob.glob(TERMS)):
        out += glob.glob(os.path.join(h, ic_sym, "*.hcc"))
    return out

def ic_m1(sym):
    ic = IC_NAME.get(sym, sym); T = {}
    for f in terminal_files(ic):
        try: t, a = parse_hcc(f)
        except OSError: continue
        t, a = drop_break_start(t, a)
        for x, y in zip(to_utc(t).tolist(), a): T.setdefault(x, y)
    ts = np.array(sorted(T), np.int64)
    a = np.array([T[k] for k in ts]).reshape(-1, 4)
    bad = G.stale_mask(ts, a, sym, step=60) if len(ts) else np.zeros(0, bool)
    return ts[~bad], a[~bad]

def _atomic_npz(p, **kw):
    tmp = p + ".tmp.npz"; np.savez(tmp, **kw)
    try:
        st = os.stat(os.path.dirname(p)); os.chown(tmp, st.st_uid, st.st_gid)
    except OSError: pass
    os.chmod(tmp, 0o644); os.replace(tmp, p)

def _rcsv(f):
    R = {}
    try:
        for line in open(f):
            x = line.strip().split(",")
            if len(x) >= 5: R[int(x[0])] = tuple(map(float, x[1:5]))
    except OSError: pass
    return R

def base_m5(sym, hist_dir=HIST):
    """history M5 + live cache + IC/FP archives, stale-free, WITHOUT any backfill (the same merge the loaders do)."""
    d = np.load(os.path.join(hist_dir, "m5_%s.npz" % sym)); t = d["t"].astype(np.int64); a = d["a"].astype(float)
    rows = {}
    try:
        c = np.load(os.path.join(hist_dir, "live_m5_%s.npz" % sym))
        for x, y in zip(c["t"], c["a"]): rows.setdefault(int(x), tuple(map(float, y)))
    except OSError: pass
    for b in ("ic_markets", "fp_markets"):
        for k, v in _rcsv(os.path.join(ARCH, b, "%s-M5.csv" % sym)).items(): rows.setdefault(k, v)
    lt = np.array(sorted(k for k in rows if k > t[-1]), np.int64)
    if len(lt): t = np.r_[t, lt]; a = np.r_[a, np.array([rows[k] for k in lt]).reshape(-1, 4)]
    bad = G.stale_mask(t, a, sym); return t[~bad], a[~bad]

def m5_from_m1(t1, a1):
    """aggregate M1 -> M5 (open of first, max high, min low, close of last); a bucket needs >= 1 M1 bar."""
    if not len(t1): return np.zeros(0, np.int64), np.zeros((0, 4))
    k = t1 // 300; idx = np.r_[0, np.flatnonzero(np.diff(k)) + 1]
    o = a1[idx, 0]; c = a1[np.r_[idx[1:] - 1, len(t1) - 1], 3]
    return k[idx] * 300, np.stack([o, np.maximum.reduceat(a1[:, 1], idx), np.minimum.reduceat(a1[:, 2], idx), c], 1)

def _basis_curve(T, A, t5, a5, win=2, n_min=20):
    """IC - system close difference per UTC day, pooled over +-win days (median); -> f(t) interpolating between days that have >= n_min
    common M5 bars (flat beyond the ends), or None when there is nothing to compare."""
    c, i1, i2 = np.intersect1d(T, t5, return_indices=True)
    if len(c) < n_min: return None
    d = a5[i2, 3] - A[i1, 3]; day = c // 86400
    ud = np.unique(day); vals = []; dd = []
    for u in ud:
        lo, hi = np.searchsorted(day, [u - win, u + win + 1])
        if hi - lo >= n_min: vals.append(float(np.median(d[lo:hi]))); dd.append(u + 0.5)
    if not vals: return None
    dd = np.array(dd); vals = np.array(vals)
    return lambda tt: np.interp(np.asarray(tt, float) / 86400.0, dd, vals)

def build(sym, hist_dir=HIST, write=True):
    """-> report dict. Fills every M5 bucket (and M1 minute) that IC Markets' own terminal history has and the system history lacks: the
    13 Nov - 2 Dec hole, the tail after the last history bar, XTI/US30 2026 holes, and the short session-edge holes where the HistData
    calendar differs from IC (index 20:00-22:00 UTC, the US/EU DST weeks, ...). The history is HistData / Binance / Dukascopy bid and the IC
    bars are IC Markets, so each filled row is shifted by the median price difference over the surrounding +-2 days (0 against IC-native bars)."""
    rep = {"symbol": sym, "m1_rows": 0, "m5_rows": 0, "m5_holes": [], "m1_holes": []}
    t1, a1 = ic_m1(sym)
    if not len(t1): rep["note"] = "no IC terminal M1 history"; return rep
    rep["ic_m1_from"] = int(t1[0]); rep["ic_m1_to"] = int(t1[-1])
    try: T, A = base_m5(sym, hist_dir)
    except OSError: return dict(rep, note="no M5 history")
    t5, a5 = m5_from_m1(t1, a1)
    f = _basis_curve(T, A, t5, a5)
    for g0, g1, miss in G.gaps(T, sym): rep["m5_holes"].append([int(g0), int(g1), int(miss)])
    sel5 = ~np.isin(t5, T) & (t5 < t1[-1] - 300)         # last bucket may still be forming
    b5 = f(t5[sel5]) if f is not None else np.zeros(int(sel5.sum()))
    add_t = t5[sel5]; add_a = a5[sel5] - b5[:, None]
    m1h = None
    try:
        d1 = np.load(os.path.join(hist_dir, "m1_%s.npz" % sym)); m1h = d1["t"].astype(np.int64)
        for g0, g1, miss in G.gaps(m1h, sym): rep["m1_holes"].append([int(g0), int(g1), int(miss)])
    except OSError: pass
    sel = np.ones(len(t1), bool) if m1h is None else ~np.isin(t1, m1h)
    b1 = f(t1[sel]) if f is not None else np.zeros(int(sel.sum()))
    if write:
        bt, ba, bs = G.backfill(sym, hist_dir)
        keep = ~np.isin(bt, t5) & (bs != SRC_IC_TERMINAL)   # older FP/Yahoo/H1 rows inside IC coverage are superseded; every IC-terminal row is regenerated each run
        T2 = np.r_[bt[keep], add_t]; A2 = np.r_[ba[keep], add_a]; S2 = np.r_[bs[keep], np.full(len(add_t), SRC_IC_TERMINAL, np.int8)]
        o = np.argsort(T2, kind="stable"); T2, A2, S2 = T2[o], A2[o], S2[o]
        _atomic_npz(os.path.join(hist_dir, "backfill_m5_%s.npz" % sym), t=T2, a=A2, src=S2)
        _atomic_npz(os.path.join(hist_dir, "backfill_m1_%s.npz" % sym), t=t1[sel], a=a1[sel] - b1[:, None], src=np.full(int(sel.sum()), SRC_IC_TERMINAL, np.int8))
    rep["m5_rows"] = int(len(add_t)); rep["m1_rows"] = int(sel.sum())
    rep["basis_median"] = round(float(np.median(b5)), 4) if len(b5) else 0.0
    return rep

def main():
    if G.off(): print("feed guard off"); return 0
    out = {}
    for sym in SYMS:
        try: out[sym] = build(sym)
        except Exception as e: out[sym] = {"symbol": sym, "error": repr(e)[:200]}
    try:
        with open(os.path.join(HIST, ".backfill_report.tmp"), "w") as fh: json.dump({"t": int(time.time()), "symbols": out}, fh)
        os.replace(os.path.join(HIST, ".backfill_report.tmp"), os.path.join(HIST, "backfill_report.json"))
    except OSError: pass
    for s, r in out.items(): print(s, {k: v for k, v in r.items() if k not in ("m5_holes", "m1_holes")}, "m5 holes filled", len(r.get("m5_holes", [])), "m1 holes", len(r.get("m1_holes", [])))
    return 0

if __name__ == "__main__":
    sys.exit(main())
