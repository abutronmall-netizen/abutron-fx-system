"""Abutron Research Cycle - multi-timeframe (MTF) strategy families.
David 10 Dec 2026 23:46 SAST (t591u): Direction = H4, Confirmation = H1, Entry = M15.

RESEARCH ONLY: pure functions over M5 bars (resampled to M15/H1/H4 exactly like engine.resample). No broker access.
Structure (fixed for every MTF family):
  * DIRECTION (H4): last CLOSED H4 bar. dir=ema200: close vs EMA200(H4). dir=ema50_200: close>EMA50>EMA200 (or <<).
  * CONFIRMATION (H1): the existing H1 trigger (Donchian n-bar close break / ROC-in-ATR momentum / Asia-range break)
    on a CLOSED H1 bar, in the SAME direction as H4. It ARMS the setup for arm_h hours (arm_h H1 bars).
    A new confirmation replaces the armed one. One trade per confirmation.
  * ENTRY (M15): while armed and H4 still agrees, on a CLOSED M15 bar:
      entry=pb    : an earlier armed M15 bar pulled back to EMA20(M15), then this bar closes back beyond EMA20(M15)
                    AND beyond the previous M15 bar's high (BUY) / low (SELL);
      entry=swing : an M15 fractal(2) swing high (BUY) / low (SELL) forms after the H1 confirmation, then this bar
                    closes beyond it.
  * STOP: latest confirmed M15 fractal swing low (BUY) / high (SELL) within 40 M15 bars -/+ 0.1 ATR14(M15);
          fallback 1.5 ATR(M15); floor floor_k x ATR(M15); cap cap_k x ATR14(H1). TARGET = rr x stop distance.
  * EXIT: SL or TP only (live runner/EA never time-close), so hold_h = 720 h is a 30-day safety cap, not a time exit.
"""
from __future__ import annotations
import numpy as np
import engine as E

M15, H1, H4 = 900, 3600, 14400
NO_TIME_EXIT_H = 720
_DIR = ["ema200", "ema50_200"]; _ENT = ["pb", "swing"]
FAMILIES_MTF = {
    "mtf_donchian": {"fn": None, "grid": {"n": [20, 55], "h1_trend": [200], "dir": _DIR, "entry": _ENT, "arm_h": [4, 6, 8],
                                          "floor_k": [1.0], "cap_k": [2.0, 3.0], "rr": [2.0, 3.0], "hold_h": [NO_TIME_EXIT_H]}},
    "mtf_momentum": {"fn": None, "grid": {"n": [12, 24], "thr": [2.5], "h1_trend": [200], "dir": _DIR, "entry": _ENT, "arm_h": [4, 6, 8],
                                          "floor_k": [1.0], "cap_k": [2.0, 3.0], "rr": [2.0, 3.0], "hold_h": [NO_TIME_EXIT_H]}},
    "mtf_session": {"fn": None, "grid": {"rs": [0], "re": [6, 7], "end": [12, 15], "buf": [0.0, 0.1], "dir": _DIR, "entry": _ENT,
                                         "arm_h": [4, 6, 8], "floor_k": [1.0], "cap_k": [2.0, 3.0], "rr": [1.5, 2.0, 3.0], "hold_h": [NO_TIME_EXIT_H]}},
}


def _asof(tc_src, vals, tq, fill=0):
    j = np.searchsorted(tc_src, tq, side="right") - 1
    return np.where(j >= 0, vals[np.maximum(j, 0)], fill)


def h4_direction(t5, b5, mode):
    t4, b4 = E.resample(t5, b5, H4); c = b4[:, 3]; e200 = E.ema(c, 200)
    if mode == "ema50_200":
        e50 = E.ema(c, 50)
        d = np.where((c > e50) & (e50 > e200), 1, np.where((c < e50) & (e50 < e200), -1, 0))
    else:
        d = np.where(c > e200, 1, np.where(c < e200, -1, 0))
    d = d.astype(np.int8); d[:200] = 0
    return t4 + H4, d


def _session_h1(t1, b1, t5, b5, p):
    side = np.zeros(len(t1), np.int8)
    hr5 = (t5 % 86400) / 3600.0
    m = (hr5 >= p["rs"]) & (hr5 < p["re"])
    if not m.any():
        return side
    days = t5[m] // 86400; hi5 = b5[m, 1]; lo5 = b5[m, 2]
    ud, idx = np.unique(days, return_index=True)
    hi = np.maximum.reduceat(hi5, idx); lo = np.minimum.reduceat(lo5, idx); cnt = np.diff(np.r_[idx, len(days)])
    rng = {int(d): (float(h), float(l), int(c)) for d, h, l, c in zip(ud, hi, lo, cnt)}
    done = set()
    for i in range(len(t1)):
        ho = (t1[i] % 86400) / 3600.0
        if ho < p["re"] or ho + 1 > p["end"]:
            continue
        d = int(t1[i] // 86400)
        if d in done:
            continue
        r = rng.get(d)
        if not r or r[2] < 12:
            continue
        h, l, _ = r; w = h - l
        if w <= 0:
            continue
        c = b1[i, 3]
        if c > h + p["buf"] * w:
            side[i] = 1; done.add(d)
        elif c < l - p["buf"] * w:
            side[i] = -1; done.add(d)
    return side


def h1_confirm(t5, b5, fam, p):
    t1, b1 = E.resample(t5, b5, H1)
    if fam == "mtf_donchian":
        s, _, _ = E.s_donchian(b1, {"n": p["n"], "trend": p.get("h1_trend", 200), "atr_k": 1.0, "rr": 1.0})
    elif fam == "mtf_momentum":
        s, _, _ = E.s_momentum(b1, {"n": p["n"], "thr": p["thr"], "trend": p.get("h1_trend", 200), "atr_k": 1.0, "rr": 1.0})
    elif fam == "mtf_session":
        s = _session_h1(t1, b1, t5, b5, p)
    else:
        raise ValueError("unknown MTF family " + fam)
    return t1 + H1, np.asarray(s, np.int8), b1


def _fractals(b):
    lo, hi = b[:, 2], b[:, 1]; n = len(lo)
    clo = np.full(n, np.nan); chi = np.full(n, np.nan)   # value of the fractal CONFIRMED at bar i (pivot i-2)
    if n > 5:
        wl = np.lib.stride_tricks.sliding_window_view(lo, 5); wh = np.lib.stride_tricks.sliding_window_view(hi, 5)
        il = np.flatnonzero(wl[:, 2] == wl.min(1)) + 2; ih = np.flatnonzero(wh[:, 2] == wh.max(1)) + 2
        il = il[il + 2 < n]; ih = ih[ih + 2 < n]
        clo[il + 2] = lo[il]; chi[ih + 2] = hi[ih]
    return clo, chi


def _ffill(x, max_age):
    idx = np.where(np.isfinite(x), np.arange(len(x)), -1); idx = np.maximum.accumulate(idx)
    v = np.where(idx >= 0, x[np.maximum(idx, 0)], np.nan); v[(np.arange(len(x)) - idx) > max_age] = np.nan
    return v


def signals(t5, b5, fam, p):
    """-> (tc15 signal-known times, side, dist, rr, confirm_h1_close) aligned to M15 bars (closed bars only)."""
    t15, b15 = E.resample(t5, b5, M15); tc15 = t15 + M15; n = len(t15)
    side = np.zeros(n, np.int8); dist = np.zeros(n); conf = np.zeros(n, np.int64); rr = np.full(n, float(p["rr"]))
    if n < 300:
        return tc15, side, dist, rr, conf
    t4c, d4 = h4_direction(t5, b5, p["dir"])
    t1c, s1, b1 = h1_confirm(t5, b5, fam, p)
    a1 = E.atr(b1, 14)
    dir15 = _asof(t4c, d4, tc15); ah15 = _asof(t1c, a1, tc15, np.nan)
    c15 = b15[:, 3]; e20 = E.ema(c15, 20); a15 = E.atr(b15, 14)
    clo, chi = _fractals(b15)
    swl = _ffill(clo, 40); swh = _ffill(chi, 40)
    d4_at1 = _asof(t4c, d4, t1c)
    ci = np.flatnonzero((s1 != 0) & (s1 == d4_at1))
    cj = np.searchsorted(tc15, t1c[ci], side="right")
    k = 0; arm_s = 0; arm_T = 0; arm_end = 0; pulled = False; sw = np.nan; used = True
    arm_sec = int(p["arm_h"] * 3600); pb = p["entry"] == "pb"; fl = float(p["floor_k"]); cap = float(p["cap_k"])
    for i in range(1, n):
        while k < len(ci) and cj[k] <= i:
            arm_s = int(s1[ci[k]]); arm_T = int(t1c[ci[k]]); arm_end = arm_T + arm_sec
            pulled = False; sw = np.nan; used = False; k += 1
        if used or arm_s == 0 or tc15[i] > arm_end:
            continue
        s = arm_s; c = c15[i]
        if dir15[i] != s:
            continue
        if pb:
            trig = pulled and ((c > e20[i] and c > b15[i - 1, 1]) if s == 1 else (c < e20[i] and c < b15[i - 1, 2]))
            if (s == 1 and b15[i, 2] <= e20[i]) or (s == -1 and b15[i, 1] >= e20[i]):
                pulled = True
        else:
            trig = np.isfinite(sw) and ((c > sw) if s == 1 else (c < sw))
            v = chi[i] if s == 1 else clo[i]
            if np.isfinite(v) and t15[i - 2] >= arm_T:
                sw = v
        if not trig:
            continue
        a = a15[i]
        if not (np.isfinite(a) and a > 0):
            continue
        lvl = swl[i] if s == 1 else swh[i]
        raw = (c - (lvl - 0.1 * a)) if s == 1 else ((lvl + 0.1 * a) - c)
        d = raw if (np.isfinite(raw) and raw > 0) else 1.5 * a
        d = max(d, fl * a)
        if np.isfinite(ah15[i]) and ah15[i] > 0:
            d = min(d, cap * ah15[i])
        side[i] = s; dist[i] = d; conf[i] = arm_T; used = True
    return tc15, side, dist, rr, conf


def run(sym, t5, b5, fam, p):
    tc, side, dist, rr, _ = signals(t5, b5, fam, p)
    return E.simulate(sym, t5, b5, tc, side, dist, rr, p["hold_h"])


def trades_with_conf(sym, t5, b5, fam, p):
    """[(trade_tuple, confirm_h1_close)] for cross-strategy de-duplication."""
    tc, side, dist, rr, conf = signals(t5, b5, fam, p)
    tr = E.simulate(sym, t5, b5, tc, side, dist, rr, p["hold_h"])
    nz = np.flatnonzero(side != 0); ent = np.searchsorted(t5, tc[nz], side="left")
    m = {}
    for e, i in zip(ent, nz):
        if e < len(t5):
            m.setdefault((int(t5[e]), int(side[i])), int(conf[i]))
    return [(x, m.get((x[0], x[2]), 0)) for x in tr]
