"""Pullback / reversal BUY strategies for XAUUSD (David pt637u / pt638u, 11 Dec 2026). RESEARCH CYCLE, DEMO only.
Pure functions (no I/O, no network): used by pullback_signals.py (plan writer, strategy B) and shadow_bounce_buy.py (log-only, strategy A).
All logic is causal: a signal at M5 bar j uses bars <= j only (M15 bars only once fully closed).
  B  pullback_fvg_buy : M15 swing-high break of structure (BOS) -> buy limit at the midpoint of the latest bullish M15 FVG of the impulse,
                        stop 0.1 M5-ATR under the impulse low, target 3R from the limit, H4 EMA200 trend must not be down,
                        limit valid 24 M5 bars (2 h), no entries 20:30-00:30 UTC, stop distance 0.5 M5-ATR .. 2.5 H1-ATR, one trade at a time.
  A  sweep+CHoCH bounce (shadow only) : new 24h (288 M5) low swept, then M5 close above the last M5 swing high within 36 bars while price
                        is below the 24h mid (discount); market entry at that close, stop 0.1 ATR under the sweep low, target 3R or 24h range top.
Backtest parity: study /root/pullback-strategy-study/study.py (strat_B / strat_A); checked by parity.py there."""
from __future__ import annotations
import os, sys, hashlib, json
sys.path.insert(0, "/opt/abutron-research-cycle/vendor"); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
import engine as E

HOLD = 12 * 24 * 5          # max hold, M5 bars (5 days), same as the lineup study
WAIT = 24                   # limit validity after the signal bar (M5 bars)
B_FAMILY = "pullback_fvg_buy"
B_PARAMS = {"tf_s": 900, "fractal": 2, "rr": 3.0, "wait_m5": WAIT, "stop_atr_m5": 0.1, "d_min_atr_m5": 0.5, "d_max_atr_h1": 2.5,
            "h4_trend": True, "discount_only": False, "no_entry_utc": [20.5, 0.5], "side": "BUY"}
def _hash(p): return hashlib.sha1(json.dumps(p, sort_keys=True).encode()).hexdigest()[:8]
B_ID = "%s-%s:XAUUSD" % (B_FAMILY, _hash(B_PARAMS))
A_FAMILY = "bounce_buy"
A_PARAMS = {"lookback_m5": 288, "window_m5": 36, "target": "range_top_24h", "min_rr": 1.5, "stop_atr_m5": 0.1, "h4_trend": False, "entry": "market", "discount_only": True, "side": "BUY"}
A_ID = "%s-%s:XAUUSD" % (A_FAMILY, _hash(A_PARAMS))

def prep(t5, b5):
    H, Lo, C = b5[:, 1], b5[:, 2], b5[:, 3]
    atr5 = E.sma(E.tr(b5), 14)
    t1, b1 = E.resample(t5, b5, 3600); a1 = E.atr(b1, 14)
    jh = np.searchsorted(t1 + 3600, t5 + 300, side="right") - 1
    atrh1 = np.where(jh >= 0, a1[np.maximum(jh, 0)], np.nan)
    return atr5, atrh1

def fractals(H, Lo):
    n = len(H); fh = np.zeros(n, bool); fl = np.zeros(n, bool)
    if n >= 5:
        fh[2:-2] = (H[2:-2] > H[1:-3]) & (H[2:-2] > H[:-4]) & (H[2:-2] >= H[3:-1]) & (H[2:-2] >= H[4:])
        fl[2:-2] = (Lo[2:-2] < Lo[1:-3]) & (Lo[2:-2] < Lo[:-4]) & (Lo[2:-2] <= Lo[3:-1]) & (Lo[2:-2] <= Lo[4:])
    return fh, fl

def _rmax(x, n): return np.r_[np.full(n - 1, np.nan), np.lib.stride_tricks.sliding_window_view(x, n).max(1)] if len(x) >= n else np.full(len(x), np.nan)
def _rmin(x, n): return np.r_[np.full(n - 1, np.nan), np.lib.stride_tricks.sliding_window_view(x, n).min(1)] if len(x) >= n else np.full(len(x), np.nan)

def bad_hour(t_open):
    h = (int(t_open) % 86400) / 3600.0
    return 20.5 <= h or h < 0.5

def cost_at(t_open, price): return E.cost_price("XAUUSD", int(t_open), price)

def sim_trade(H, Lo, C, k0, ep, L, Tg, hold, cost):
    """BUY walk from bar k0 inclusive: first SL/TP touch (same bar -> SL). -> (R_net, k_rel, outcome) or None while still open / bar k0 missing."""
    n = len(H); d = abs(ep - L)
    if d <= 0 or k0 >= n: return None
    j1 = min(n, k0 + hold); h = H[k0:j1]; l = Lo[k0:j1]
    hs = l <= L; ht = h >= Tg
    big = 10 ** 9
    iS = int(np.argmax(hs)) if hs.any() else big; iT = int(np.argmax(ht)) if ht.any() else big
    if iS == big and iT == big:
        if j1 - k0 < hold: return None
        k = len(h) - 1; x = float(C[k0 + k]); out = "TIME"
    elif iS <= iT: k = iS; x = L; out = "SL"
    else: k = iT; x = Tg; out = "TP"
    return ((x - ep) - cost) / d, k, out

def wait_fill(Lo, N, j0, lim, n, L):
    """BUY limit. -> (status, k): FILLED | STOPPED (stop touched before/with no fill) | EXPIRED | PENDING (not enough closed bars yet)."""
    for k in range(j0 + 1, j0 + 1 + n):
        if k >= N: return "PENDING", None
        hitL = Lo[k] <= L; hitE = Lo[k] <= lim
        if hitL and not hitE: return "STOPPED", None
        if hitE: return "FILLED", k
    return "EXPIRED", None

def _trade(sid, status, t5, j, k0, ep, L, Tg, res, extra=None):
    o = dict(sid=sid, status=status, s=1, j0=int(j), k0=None if k0 is None else int(k0), t=int(t5[j]), tc=int(t5[j]) + 300, e=float(ep), L=float(L), T=float(Tg),
             d=float(abs(ep - L)), kx=None, R=None, outcome=None)
    if res is not None:
        o.update(R=float(res[0]), kx=int(k0 + res[1]), outcome=res[2])
    if extra: o.update(extra)
    return o

def scan_b(t5, b5, h4_at, hold=HOLD, wait=WAIT, require_h4=True, rr=3.0):
    """Strategy B over the given M5 bars (closed bars only). h4_at(tc) -> sign of the last closed H4 close - EMA200 at time tc.
    -> list of dicts: status FILLED (R/outcome set, or OPEN when still running: outcome None) | PENDING (limit live) | STOPPED | EXPIRED."""
    N = len(t5)
    if N < 400: return []
    H, Lo, C = b5[:, 1], b5[:, 2], b5[:, 3]
    atr5, atrh1 = prep(t5, b5)
    t15, b15 = E.resample(t5, b5, 900)
    nc = int(np.searchsorted(t15 + 900, t5[-1] + 300, side="right")); t15 = t15[:nc]; b15 = b15[:nc]
    H15, L15, C15 = b15[:, 1], b15[:, 2], b15[:, 3]; n15 = len(t15)
    f15h, _ = fractals(H15, L15)
    out = []; sw = None; busy = -1
    for b in range(30, n15):
        i = b - 2
        if f15h[i]: sw = i
        if sw is None: continue
        lvl = H15[sw]
        if not (C15[b] > lvl and C15[b - 1] <= lvl): continue
        sw_used = sw; sw = None
        lo0 = max(0, sw_used - 20); k_ext = int(np.argmin(L15[lo0:b + 1])) + lo0
        xm = L15[k_ext]
        fvg = None
        for k in range(b, k_ext + 1, -1):
            if L15[k] > H15[k - 2]: fvg = (L15[k], H15[k - 2]); break
        if fvg is None: continue
        ep = (fvg[0] + fvg[1]) / 2
        j = int(np.searchsorted(t5, t15[b] + 900) - 1)
        if j < 0 or j >= N or j <= busy or bad_hour(t5[j]): continue
        if require_h4 and h4_at(int(t5[j]) + 300) < 0: continue
        L = xm - 0.1 * atr5[j]; d = abs(ep - L)
        if not (0.5 * atr5[j] <= d <= 2.5 * atrh1[j]): continue
        if (C[j] - ep) <= 0: continue
        st, k0 = wait_fill(Lo, N, j, ep, wait, L)
        Tg = ep + rr * d
        if st != "FILLED":
            out.append(_trade(B_ID, st, t5, j, None, ep, L, Tg, None, dict(expires_t=int(t5[j]) + 300 + wait * 300, sig_close=float(C[j]))))
            continue
        res = sim_trade(H, Lo, C, k0, ep, L, Tg, hold, cost_at(t5[k0], ep))
        out.append(_trade(B_ID, "FILLED", t5, j, k0, ep, L, Tg, res, dict(expires_t=int(t5[j]) + 300 + wait * 300, sig_close=float(C[j]))))
        busy = res and (k0 + res[1]) or 10 ** 12          # still open -> busy
    return out

def scan_a(t5, b5, tp="3R", lb=288, W=36, h4_at=None, hold=HOLD):
    """Strategy A (BUY only, market entry at the CHoCH bar close, no H4 filter unless h4_at is given). tp: '3R' | 'rng' (24h high, min 1.5R)."""
    N = len(t5)
    if N < lb + 50: return []
    H, Lo, C, O = b5[:, 1], b5[:, 2], b5[:, 3], b5[:, 0]
    atr5, atrh1 = prep(t5, b5); fh, _ = fractals(H, Lo)
    HIx, LOx = _rmax(H, lb), _rmin(Lo, lb)
    sid = "bounce_buy_A_" + tp
    out = []; arm = None; last_f = None; busy = -1
    for j in range(lb + 5, N):
        i = j - 2
        if fh[i]: last_f = i
        prevx = LOx[j - 1]; ext = Lo[j]
        if ext < prevx:
            if arm is None or (ext - arm[1]) < 0:
                lvl = None
                if last_f is not None and j - last_f <= 48: lvl = H[last_f]
                arm = (j, ext, lvl) if lvl is not None else None
            continue
        if arm is None: continue
        m, xm, lvl = arm
        if j - m > W: arm = None; continue
        if not (C[j] - lvl) > 0: continue
        arm = None
        if j <= busy or bad_hour(t5[j]): continue
        mid = (HIx[j] + LOx[j]) / 2
        if (C[j] - mid) > 0: continue
        if h4_at is not None and h4_at(int(t5[j]) + 300) < 0: continue
        L = xm - 0.1 * atr5[j]; e0 = C[j]; d0 = abs(e0 - L)
        if not (0.5 * atr5[j] <= d0 <= 2.5 * atrh1[j]): continue
        k0, ep = j + 1, e0; d = abs(ep - L)
        if tp == "3R": Tg = ep + 3 * d
        else:
            Tg = HIx[j]
            if abs(Tg - ep) < 1.5 * d: Tg = ep + 1.5 * d
        res = sim_trade(H, Lo, C, k0, ep, L, Tg, hold, cost_at(t5[k0], ep) if k0 < N else cost_at(t5[j] + 300, ep))
        out.append(_trade(sid, "FILLED", t5, j, k0, ep, L, Tg, res, dict(range_top=float(HIx[j]), range_low=float(LOx[j]), sweep_low=float(xm))))
        busy = (k0 + res[1]) if res else 10 ** 12
    return out
