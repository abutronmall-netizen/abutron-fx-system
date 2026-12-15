"""Swing-structure trend (David 11 Dec 2026 12:08 SAST "FIX THIS 2 FUCKING PROBLEMS NOW": the H4 EMA200 trend line lags).

Deterministic, causal, pure numpy. On bars of any timeframe (used on closed H4 and H1 bars):
  * swing pivots = fractal(2): bar i is a swing high when its high is above the 2 bars before it and >= the 2 bars after it
    (same definition as pullback_fvg.fractals); swing low mirrored. A pivot is only CONFIRMED when bar i+2 has closed.
  * after each closed bar k, with the last two confirmed swing highs (SH1 older, SH2 newer) and swing lows (SL1, SL2):
        +1 (up)   if SH2 > SH1 and SL2 > SL1   (higher high + higher low)
        -1 (down) if SH2 < SH1 and SL2 < SL1   (lower high + lower low)
         0 (neutral) otherwise, or with fewer than two pivots of either kind.
"Trend not down" gates allow BUYs on +1 or 0 and SELLs on -1 or 0 (a trade is skipped only when trend * side < 0).
Revert switch: RC_TREND_MODE=ema200 (all gates) or the per-strategy map in ros_fixes.TREND_MODE.
"""
from __future__ import annotations
import numpy as np

FRACTAL = 2

def pivots(H, Lo, k=FRACTAL):
    n = len(H); fh = np.zeros(n, bool); fl = np.zeros(n, bool)
    if n >= 2 * k + 1:
        c = slice(k, n - k)
        fh[c] = True; fl[c] = True
        for j in range(1, k + 1):
            fh[c] &= (H[k:n - k] > H[k - j:n - k - j]) & (H[k:n - k] >= H[k + j:n - k + j])
            fl[c] &= (Lo[k:n - k] < Lo[k - j:n - k - j]) & (Lo[k:n - k] <= Lo[k + j:n - k + j])
    return fh, fl

def trend(b, k=FRACTAL):
    """b: (n,4) OHLC of CLOSED bars -> int8 array, value known at the close of each bar."""
    b = np.asarray(b, float).reshape(-1, 4); n = len(b)
    out = np.zeros(n, np.int8)
    if n < 2 * k + 1: return out
    fh, fl = pivots(b[:, 1], b[:, 2], k)
    sh = []; sl = []
    for i in range(n):
        p = i - k                          # pivot at p is confirmed once bar i = p + k has closed
        if p >= k:
            if fh[p]: sh.append(b[p, 1]); sh = sh[-2:]
            if fl[p]: sl.append(b[p, 2]); sl = sl[-2:]
        if len(sh) == 2 and len(sl) == 2:
            if sh[1] > sh[0] and sl[1] > sl[0]: out[i] = 1
            elif sh[1] < sh[0] and sl[1] < sl[0]: out[i] = -1
    return out

def last_pivots(b, k=FRACTAL):
    """for reporting: last two confirmed swing highs and lows (index, price)."""
    b = np.asarray(b, float).reshape(-1, 4); n = len(b)
    fh, fl = pivots(b[:, 1], b[:, 2], k)
    ok = np.arange(n) <= n - 1 - k
    hi = [(int(i), float(b[i, 1])) for i in np.flatnonzero(fh & ok)][-2:]
    lo = [(int(i), float(b[i, 2])) for i in np.flatnonzero(fl & ok)][-2:]
    return hi, lo
