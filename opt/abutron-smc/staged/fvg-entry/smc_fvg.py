"""SMC FVG/IFVG retest entry (David Walker 9 Dec 2026 09:56 SAST, approved for all accounts incl. ULTIMA live).
David's manual method: Telegram signal = alert only -> M5 CHoCH confirmed on the CLOSE of the bar that breaks the last internal swing
(k=1 fractal, not the slower k=2 external swing that made the bot 20 min late on 9 Dec) -> the impulse leaves an FVG (or inverts an
opposite FVG = IFVG) on M5, with an M15 FVG/IFVG in the same area -> price comes back to it (a near-touch counts) -> an ENGULFING candle
(M1 or M5) confirms -> enter at market from discount (buys) / premium (sells) of the M15 dealing range, toward the opposite zone.
Pure functions; closed bars only (dict of numpy arrays t,o,h,l,c, t = bar open UTC seconds, sec = bar length)."""
import numpy as np
import smc_core as SC

def atr(b, ci, n=14):
    h, l, c = b['h'], b['l'], b['c']
    if ci < 0 or len(h) == 0: return 0.0
    pc = np.r_[c[0], c[:-1]]; tr = np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc)))
    return float(np.mean(tr[max(0, ci - n + 1):ci + 1]))

def choch_events(b, k=1):
    """CHoCH events on internal structure (fractal k). end = close time of the breaking bar (confirmation on candle close)."""
    tr, chi, olo, ohi = SC.structure(b, k)
    flip = np.flatnonzero((tr != 0) & (np.r_[0, tr[:-1]] != tr))
    return dict(i=flip, end=b['t'][flip] + b['sec'], sd=tr[flip], lo=olo[flip], hi=ohi[flip])

def ob_bar(b, ci, sd, zlo, zhi, back=40):
    """Index of the order-block candle of the CHoCH at ci (the candle whose low/high defines the OB edge)."""
    for j in range(ci, max(-1, ci - back), -1):
        if sd == 1 and abs(b['l'][j] - zlo) < 1e-9: return j
        if sd == -1 and abs(b['h'][j] - zhi) < 1e-9: return j
    return max(0, ci - 6)

def zones(b, i0, i1, sd, inv_lb=24):
    """Direction-sd FVGs whose 3rd candle is in [i0+1, i1] plus IFVGs (opposite FVGs from [i0-inv_lb, i1] that a close
    in [i0, i1] went through). -> list of dict(lo, hi, ready=index of the bar that completes it, kind)."""
    h, l, c = b['h'], b['l'], b['c']; n = len(h); i1 = min(i1, n - 1); out = []
    for i in range(max(2, i0 + 1), i1 + 1):
        if sd == 1 and l[i] > h[i - 2]: out.append(dict(lo=float(h[i - 2]), hi=float(l[i]), ready=i, kind="FVG"))
        if sd == -1 and h[i] < l[i - 2]: out.append(dict(lo=float(h[i]), hi=float(l[i - 2]), ready=i, kind="FVG"))
    for i in range(max(2, i0 - inv_lb), i1 + 1):
        if sd == 1 and h[i] < l[i - 2]:      # bearish FVG [h[i], l[i-2]] inverted by a close above its top
            lo, hi = float(h[i]), float(l[i - 2])
            k = next((k for k in range(max(i + 1, i0), i1 + 1) if c[k] > hi), None)
            if k is not None and not (c[i + 1:k] > hi).any(): out.append(dict(lo=lo, hi=hi, ready=k, kind="IFVG"))
        if sd == -1 and l[i] > h[i - 2]:     # bullish FVG [h[i-2], l[i]] inverted by a close below its bottom
            lo, hi = float(h[i - 2]), float(l[i])
            k = next((k for k in range(max(i + 1, i0), i1 + 1) if c[k] < lo), None)
            if k is not None and not (c[i + 1:k] < lo).any(): out.append(dict(lo=lo, hi=hi, ready=k, kind="IFVG"))
    return out

def m15_zones(b15, t_from, now, sd):
    """M15 FVG/IFVG zones in direction sd completed between t_from and now (closed bars), not invalidated by a close through."""
    if len(b15['t']) < 3: return []
    i0 = int(np.searchsorted(b15['t'], t_from)); i1 = len(b15['t']) - 1
    zs = zones(b15, max(0, i0 - 1), i1, sd, inv_lb=8); out = []
    for z in zs:
        after = b15['c'][z['ready'] + 1:]
        if (sd == 1 and (after < z['lo']).any()) or (sd == -1 and (after > z['hi']).any()): continue
        out.append(dict(z, t_ready=int(b15['t'][z['ready']] + b15['sec'])))
    return out

def engulf(b, j, sd, eps=0.05):
    """Bar j engulfs bar j-1 in direction sd (body engulfing; prev bar opposite colour)."""
    if j < 1: return False
    o, c = b['o'], b['c']
    if sd == 1: return c[j - 1] < o[j - 1] and c[j] > o[j] and o[j] <= c[j - 1] + eps and c[j] >= o[j - 1]
    return c[j - 1] > o[j - 1] and c[j] < o[j] and o[j] >= c[j - 1] - eps and c[j] <= o[j - 1]

def find_trigger(b5, b15, b1, ci, cend, sd, zlo, zhi, now, post_bars=8, tol=1.0, need_m15=True, fresh=150, m15_lb=4 * 3600):
    """-> (trigger dict | None, why). The newest engulfing bar (M1 or M5) that closed within 'fresh' seconds of now, whose
    wick (this or previous bar) came to a ready, still-valid M5 FVG/IFVG zone of this impulse (within tol), closing on the right side of it."""
    i_ob = ob_bar(b5, ci, sd, zlo, zhi)
    zs = zones(b5, i_ob, ci + post_bars, sd)
    if not zs: return None, "no_fvg"
    t5 = b5['t']; n5 = len(t5)
    good = []
    for z in zs:
        ready_t = int(t5[z['ready']] + 300)
        if ready_t > now: continue
        after_c = b5['c'][z['ready'] + 1:]
        if (sd == 1 and (after_c < z['lo'] - tol).any()) or (sd == -1 and (after_c > z['hi'] + tol).any()): continue   # closed through -> dead
        m15 = None
        if need_m15:
            mz = m15_zones(b15, int(t5[i_ob]) - m15_lb, now, sd)
            m15 = next((m for m in mz if m['lo'] - tol <= z['hi'] and m['hi'] + tol >= z['lo']), None)
            if m15 is None: continue
            ready_t = max(ready_t, m15['t_ready'])
        good.append(dict(z, ready_t=ready_t, m15=m15))
    if not good: return None, ("no_m15_fvg" if need_m15 else "fvg_dead")
    best = None
    for tf, b in (("M1", b1), ("M5", b5)):
        if len(b['t']) < 2: continue
        sec = b['sec']; j = len(b['t']) - 1
        while j >= 1 and b['t'][j] + sec >= now - fresh:
            tclose = int(b['t'][j] + sec)
            if tclose <= now and engulf(b, j, sd):
                lo2 = min(b['l'][j], b['l'][j - 1]); hi2 = max(b['h'][j], b['h'][j - 1])
                for z in good:
                    if tclose - sec < z['ready_t'] - sec: continue        # retest must come after the zone exists
                    if int(b['t'][j - 1]) < z['ready_t'] - (sec if tf == "M5" else 0): continue
                    touch = (lo2 <= z['hi'] + tol) if sd == 1 else (hi2 >= z['lo'] - tol)
                    hold = (b['c'][j] > z['lo']) if sd == 1 else (b['c'][j] < z['hi'])
                    if touch and hold and (best is None or tclose > best['t_conf']):
                        best = dict(tf=tf, t_conf=tclose, ref=float(b['c'][j]), zone_lo=round(z['lo'], 2), zone_hi=round(z['hi'], 2), zone_kind=z['kind'],
                                    m15_lo=round(z['m15']['lo'], 2) if z.get('m15') else None, m15_hi=round(z['m15']['hi'], 2) if z.get('m15') else None)
            j -= 1
    if best is None: return None, "wait_retest_engulf"
    return best, None
