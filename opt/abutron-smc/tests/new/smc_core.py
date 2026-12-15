"""SMC method core (David Walker, 8 Dec 2026) - pure functions, identical rules to the backtest
(/workspace/telegram/smc_method/method.py + method3.py on the agent box, REPORT.md section 7).
All inputs are CLOSED bars only (dict of numpy arrays t,o,h,l,c with t = bar open time in UTC seconds, sec = bar length)."""
import numpy as np
K = 2
def structure(b, k=2):
    """Per-bar trend after close (+1/-1/0), CHoCH bar index, OB zone (lo, hi). Same as smc.structure in the backtest."""
    h, l, o, c = b['h'], b['l'], b['o'], b['c']; n = len(h)
    trend = np.zeros(n, int); ch_i = np.full(n, -1); ob_lo = np.full(n, np.nan); ob_hi = np.full(n, np.nan)
    sh = sl = None; sh_i = sl_i = None; tr = 0; last = (-1, np.nan, np.nan)
    for i in range(n):
        j = i - k
        if j >= k:
            if h[j] == max(h[j - k:j + k + 1]): sh, sh_i = h[j], j
            if l[j] == min(l[j - k:j + k + 1]): sl, sl_i = l[j], j
        if sh is not None and c[i] > sh and tr != 1:
            seg = range(sh_i, i + 1); lo_i = min(seg, key=lambda x: l[x])
            ob = next((x for x in range(lo_i, max(lo_i - 6, 0), -1) if c[x] < o[x]), lo_i)
            tr = 1; last = (i, l[ob], max(o[ob], c[ob]) if c[ob] < o[ob] else h[ob]); sh = None
        elif sl is not None and c[i] < sl and tr != -1:
            seg = range(sl_i, i + 1); hi_i = max(seg, key=lambda x: h[x])
            ob = next((x for x in range(hi_i, max(hi_i - 6, 0), -1) if c[x] > o[x]), hi_i)
            tr = -1; last = (i, min(o[ob], c[ob]) if c[ob] > o[ob] else l[ob], h[ob]); sl = None
        elif sh is not None and c[i] > sh: sh = None
        elif sl is not None and c[i] < sl: sl = None
        trend[i] = tr; ch_i[i], ob_lo[i], ob_hi[i] = last
    return trend, ch_i, ob_lo, ob_hi
def choch_events(b):
    tr, chi, olo, ohi = structure(b, 2)
    flip = np.flatnonzero((tr != 0) & (np.r_[0, tr[:-1]] != tr))
    return dict(i=flip, end=b['t'][flip] + b['sec'], sd=tr[flip], lo=olo[flip], hi=ohi[flip])
def pivots(b, k):
    h, l = b['h'], b['l']; n = len(h); ph = np.zeros(n, bool); pl = np.zeros(n, bool)
    for j in range(k, n - k):
        if h[j] == h[j - k:j + k + 1].max(): ph[j] = True
        if l[j] == l[j - k:j + k + 1].min(): pl[j] = True
    return ph, pl
def ob_index(b, ph, pl, ci, sd):
    h, l, o, c = b['h'], b['l'], b['o'], b['c']
    if sd == 1:
        cand = [j for j in range(max(K, ci - 300), ci - K + 1) if ph[j] and c[ci] > h[j]]
        start = cand[-1] if cand else max(0, ci - 50); lo_i = start + int(np.argmin(l[start:ci + 1]))
        return next((x for x in range(lo_i, max(lo_i - 6, 0), -1) if c[x] < o[x]), lo_i)
    cand = [j for j in range(max(K, ci - 300), ci - K + 1) if pl[j] and c[ci] < l[j]]
    start = cand[-1] if cand else max(0, ci - 50); hi_i = start + int(np.argmax(h[start:ci + 1]))
    return next((x for x in range(hi_i, max(hi_i - 6, 0), -1) if c[x] > o[x]), hi_i)
def stop_level(b, ci, sd, zlo, zhi, buf=1.0, LB=50):
    """David's stop: swept swing extreme before the OB (+buf); fallback = impulse-leg extreme (OB candle..CHoCH bar). Never inside the OB.
    -> (sl, source 'sweep'|'impulse')."""
    h, l, c = b['h'], b['l'], b['c']; ph, pl = pivots(b, K)
    ob = ob_index(b, ph, pl, ci, sd); w0 = max(K, ob - LB); ext = None
    for m in range(w0 + 1, ob):
        for p in range(w0, m):
            if p + K >= m: continue
            if sd == -1 and ph[p] and h[p] >= h[p:m].max() and h[m] > h[p] and (c[m:ob] < h[p]).any():
                x = h[m:ob].max(); ext = x if ext is None else max(ext, x)
            if sd == 1 and pl[p] and l[p] <= l[p:m].min() and l[m] < l[p] and (c[m:ob] > l[p]).any():
                x = l[m:ob].min(); ext = x if ext is None else min(ext, x)
    src = 'sweep'
    if ext is None: ext = (h[ob:ci + 1].max() if sd == -1 else l[ob:ci + 1].min()); src = 'impulse'
    ext = min(ext, zlo) if sd == 1 else max(ext, zhi)
    return float(ext - buf if sd == 1 else ext + buf), src
def dealing_range(b15, now, k=3):
    """M15 fractal (k) swing high/low confirmed at or before now -> (lo, hi) or None (same as backtest dealing_range('M15k3'))."""
    h, l, t, sec = b15['h'], b15['l'], b15['t'], b15['sec']; n = len(h); shp = slp = None
    for j in range(k, n - k):
        conf = t[j] + (k + 1) * sec
        if conf > now: break
        if h[j] == h[j - k:j + k + 1].max(): shp = h[j]
        if l[j] == l[j - k:j + k + 1].min(): slp = l[j]
    if shp is None or slp is None or shp <= slp: return None
    return float(slp), float(shp)
