"""ABUTRON setup-alert detector (David Walker, approved 10 Dec 2026 15:03 SAST). LOG-ONLY: this module places no orders.
David's manual gold checklist, per direction, on CLOSED bars only (t = bar open UTC seconds):
 1 M5 CHoCH (internal fractal k=1, same structure rules as smc_self/smc_core) -> the order block that caused it (OB lo/hi)
 2 price comes back and retests that OB (near-touch: wick within NEAR=0.5 points of the OB near edge), OB not closed through
 3 a fresh FVG or IFVG (smc_fvg rules) at/near the retest area on M5 AND on M15
 4 an M5 engulfing candle in the trade direction within RETEST_BARS bars of the first touch, closing back on the OB side
 5 buys only from discount, sells only from premium of BOTH the M15 and H1 dealing range (last confirmed fractal-3 swing high/low, 50% EQ)
 6 SL beyond the OB / retest extreme + max(0.5, 0.3 ATR14); TP = next opposite zone/liquidity (M15 range extreme, else H1) with R:R >= MIN_RR
Pure functions, vendored copies (structure from smc_self.py, zones/engulf from smc_fvg.py) so live edits to /opt/abutron-smc cannot break it."""
import numpy as np
ZONE_MODE = 'both'; NEAR = 0.5; LIFE = 36; RETEST_BARS = 6; FRESH5 = 48; M15_LB = 4 * 3600; MIN_RR = 1.5; MINRISK, MAXRISK = 1.0, 25.0

def structure(b, k=1):
    h, l, o, c = b['h'], b['l'], b['o'], b['c']; n = len(h)
    trend = np.zeros(n, int); ob_lo = np.full(n, np.nan); ob_hi = np.full(n, np.nan); ob_ix = np.full(n, -1)
    sh = sl = None; sh_i = sl_i = None; tr = 0; last = (np.nan, np.nan, -1)
    for i in range(n):
        j = i - k
        if j >= k:
            if h[j] == max(h[j - k:j + k + 1]): sh, sh_i = h[j], j
            if l[j] == min(l[j - k:j + k + 1]): sl, sl_i = l[j], j
        if sh is not None and c[i] > sh and tr != 1:
            lo_i = min(range(sh_i, i + 1), key=lambda x: l[x])
            ob = next((x for x in range(lo_i, max(lo_i - 6, 0), -1) if c[x] < o[x]), lo_i)
            tr = 1; last = (l[ob], max(o[ob], c[ob]) if c[ob] < o[ob] else h[ob], ob); sh = None
        elif sl is not None and c[i] < sl and tr != -1:
            hi_i = max(range(sl_i, i + 1), key=lambda x: h[x])
            ob = next((x for x in range(hi_i, max(hi_i - 6, 0), -1) if c[x] > o[x]), hi_i)
            tr = -1; last = (min(o[ob], c[ob]) if c[ob] > o[ob] else l[ob], h[ob], ob); sl = None
        elif sh is not None and c[i] > sh: sh = None
        elif sl is not None and c[i] < sl: sl = None
        trend[i] = tr; ob_lo[i], ob_hi[i], ob_ix[i] = last
    return trend, ob_lo, ob_hi, ob_ix

def swings_asof(b, k=3):
    h, l = b['h'], b['l']; n = len(h); SH = np.full(n, np.nan); SL = np.full(n, np.nan); sh = sl = np.nan
    for i in range(n):
        j = i - k
        if j >= k:
            if h[j] == h[j - k:j + k + 1].max(): sh = h[j]
            if l[j] == l[j - k:j + k + 1].min(): sl = l[j]
        SH[i], SL[i] = sh, sl
    return SH, SL

def atr(b, n=14):
    if len(b['c']) == 0: return np.zeros(0)
    pc = np.r_[b['c'][0], b['c'][:-1]]; tr = np.maximum(b['h'] - b['l'], np.maximum(abs(b['h'] - pc), abs(b['l'] - pc)))
    return np.convolve(tr, np.ones(n) / n)[:len(tr)]

def fvg_zones(b, i0, i1, sd, inv_lb=24):
    """smc_fvg.zones: direction-sd FVGs completed in [i0+1, i1] plus IFVGs (opposite FVGs inverted by a close in [i0, i1])."""
    h, l, c = b['h'], b['l'], b['c']; n = len(h); i1 = min(i1, n - 1); out = []
    for i in range(max(2, i0 + 1), i1 + 1):
        if sd == 1 and l[i] > h[i - 2]: out.append(dict(lo=float(h[i - 2]), hi=float(l[i]), ready=i, kind="FVG"))
        if sd == -1 and h[i] < l[i - 2]: out.append(dict(lo=float(h[i]), hi=float(l[i - 2]), ready=i, kind="FVG"))
    for i in range(max(2, i0 - inv_lb), i1 + 1):
        if sd == 1 and h[i] < l[i - 2]:
            lo, hi = float(h[i]), float(l[i - 2])
            k = next((k for k in range(max(i + 1, i0), i1 + 1) if c[k] > hi), None)
            if k is not None and not (c[i + 1:k] > hi).any(): out.append(dict(lo=lo, hi=hi, ready=k, kind="IFVG"))
        if sd == -1 and l[i] > h[i - 2]:
            lo, hi = float(h[i - 2]), float(l[i])
            k = next((k for k in range(max(i + 1, i0), i1 + 1) if c[k] < lo), None)
            if k is not None and not (c[i + 1:k] < lo).any(): out.append(dict(lo=lo, hi=hi, ready=k, kind="IFVG"))
    return out

def alive(b, z, upto, sd, tol):
    """zone not closed through (against sd) between its completion and bar upto."""
    cc = b['c'][z['ready'] + 1:upto + 1]
    return not ((sd == 1 and (cc < z['lo'] - tol).any()) or (sd == -1 and (cc > z['hi'] + tol).any()))

def engulf(b, j, sd, eps=0.05):
    if j < 1: return False
    o, c = b['o'], b['c']
    if sd == 1: return c[j - 1] < o[j - 1] and c[j] > o[j] and o[j] <= c[j - 1] + eps and c[j] >= o[j - 1]
    return c[j - 1] > o[j - 1] and c[j] < o[j] and o[j] >= c[j - 1] - eps and c[j] <= o[j - 1]

def asof(b, tclose):
    """index of the last bar of b closed at or before tclose"""
    return int(np.searchsorted(b['t'] + b['sec'], tclose, side='right') - 1)

def zone_of(SH, SL, i, px):
    if i < 0: return None
    hi, lo = SH[i], SL[i]
    if np.isnan(hi) or np.isnan(lo) or not hi > lo: return None
    eq = (hi + lo) / 2; pos = (px - lo) / (hi - lo)
    return dict(zone="discount" if px < eq else "premium", hi=round(float(hi), 2), lo=round(float(lo), 2), eq=round(float(eq), 2), pos_pct=round(100 * float(pos), 1))

class Pre:
    """Precomputed arrays for one bar set (b5, b15, bh1)."""
    def __init__(self, b5, b15, bh1):
        self.b5, self.b15, self.bh1 = b5, b15, bh1
        self.tr, self.olo, self.ohi, self.oix = structure(b5, 1); self.a5 = atr(b5); self.a15 = atr(b15)
        self.sw5 = swings_asof(b5, 3); self.sw15 = swings_asof(b15, 3); self.swh1 = swings_asof(bh1, 3)
        self.trh1 = structure(bh1, 2)[0] if len(bh1['t']) > 10 else np.zeros(len(bh1['t']), int)
        self.flips = np.flatnonzero((self.tr != 0) & (np.r_[0, self.tr[:-1]] != self.tr))

def scan(P, from_t=0, min_rr=MIN_RR):
    """-> list of alert dicts (one per CHoCH setup at most) whose confirming M5 candle closed at/after from_t. Also returns near-misses."""
    b5, b15, bh1 = P.b5, P.b15, P.bh1; t5 = b5['t']; n5 = len(t5); out = []; misses = []
    for q, i in enumerate(P.flips):
        i = int(i); sd = int(P.tr[i]); lo, hi, iob = float(P.olo[i]), float(P.ohi[i]), int(P.oix[i])
        if not (np.isfinite(lo) and np.isfinite(hi)) or iob < 0: continue
        nxt = int(P.flips[q + 1]) if q + 1 < len(P.flips) else n5
        end = min(i + LIFE, nxt - 1, n5 - 1)
        if int(t5[end]) + 300 < from_t: continue
        a = float(P.a5[i]); buf = max(0.5, 0.3 * a); tol = max(1.0, 0.25 * a)
        jt = None; ext = None; why = 'no_retest'
        for j in range(i + 1, end + 1):
            if (sd == 1 and b5['c'][j] < lo) or (sd == -1 and b5['c'][j] > hi): why = 'ob_broken'; break
            if jt is None:
                if (sd == 1 and b5['l'][j] <= hi + NEAR) or (sd == -1 and b5['h'][j] >= lo - NEAR): jt = j
                else: continue
            ext = b5['l'][j] if sd == 1 and (ext is None or b5['l'][j] < ext) else (b5['h'][j] if sd == -1 and (ext is None or b5['h'][j] > ext) else ext)
            if j - jt > RETEST_BARS: why = 'no_engulf_after_retest'; break
            if not engulf(b5, j, sd): why = 'no_engulf'; continue
            tconf = int(t5[j]) + 300
            # 3) FVG/IFVG near the retest area, M5 and M15
            area = (float(ext) - tol, hi + tol) if sd == 1 else (lo - tol, float(ext) + tol)
            z5 = [z for z in fvg_zones(b5, iob, j - 1, sd) if j - z['ready'] <= FRESH5 and z['lo'] <= area[1] and z['hi'] >= area[0] and alive(b5, z, j, sd, 0.0)]
            if not z5: why = 'no_m5_fvg'; continue
            j15 = asof(b15, tconf)
            if j15 < 3: why = 'no_m15_fvg'; continue
            i15a = int(np.searchsorted(b15['t'], int(t5[iob]) - M15_LB)); tol15 = max(tol, 0.25 * float(P.a15[j15]))
            z15 = [z for z in fvg_zones(b15, max(0, i15a - 1), j15, sd, inv_lb=8) if z['lo'] <= area[1] + tol15 and z['hi'] >= area[0] - tol15 and alive(b15, z, j15, sd, 0.0)]
            if not z15: why = 'no_m15_fvg'; continue
            E = float(b5['c'][j])
            jh = asof(bh1, tconf); j5 = j
            Z5 = zone_of(*P.sw5, j5, E); Z15 = zone_of(*P.sw15, j15, E); ZH = zone_of(*P.swh1, jh, E)
            want = 'discount' if sd == 1 else 'premium'
            ok15 = bool(Z15 and Z15['zone'] == want); okh = bool(ZH and ZH['zone'] == want)
            if not ((ok15 and okh) if ZONE_MODE == 'both' else (ok15 or okh) if ZONE_MODE == 'either' else ok15 if ZONE_MODE == 'm15' else True): why = 'zone_wrong'; misses.append(dict(choch_t=int(t5[i]), sd=sd, why=why)); break
            SLp = (min(float(ext), lo) - buf) if sd == 1 else (max(float(ext), hi) + buf); risk = abs(E - SLp)
            if not MINRISK <= risk <= MAXRISK: why = 'risk_out_of_range'; break
            tp = None; tsrc = None
            for nm, Z in (('M15', Z15), ('H1', ZH)):
                if Z is None: continue
                cand = Z['hi'] if sd == 1 else Z['lo']
                if (cand - E) * sd >= min_rr * risk: tp, tsrc = cand, nm; break
            if tp is None: why = 'rr_lt_%.1f' % min_rr; misses.append(dict(choch_t=int(t5[i]), sd=sd, why=why)); break
            if tconf < from_t: why = 'old'; break
            zk = z5[-1]; zk15 = z15[-1]
            out.append(dict(setup_id='%s:%d' % ('BUY' if sd == 1 else 'SELL', int(t5[i]) + 300), side='BUY' if sd == 1 else 'SELL', sd=sd,
                choch_t=int(t5[i]) + 300, retest_t=int(t5[jt]) + 300, conf_t=tconf, i5=j,
                entry_zone=dict(ob_lo=round(lo, 2), ob_hi=round(hi, 2), ref_entry=round(E, 2)),
                sl=round(SLp, 2), tp=round(float(tp), 2), tp_src=tsrc + ('_range_high' if sd == 1 else '_range_low'), risk=round(risk, 2), rr=round(abs(tp - E) / risk, 2),
                fvg_m5=dict(kind=zk['kind'], lo=round(zk['lo'], 2), hi=round(zk['hi'], 2)), fvg_m15=dict(kind=zk15['kind'], lo=round(zk15['lo'], 2), hi=round(zk15['hi'], 2)),
                zones=dict(M5=Z5, M15=Z15, H1=ZH), h1_trend={1: 'UP', -1: 'DOWN'}.get(int(P.trh1[jh]) if jh >= 0 else 0, 'NONE'), atr_m5=round(a, 2)))
            why = 'alert'; break
    return out, misses
