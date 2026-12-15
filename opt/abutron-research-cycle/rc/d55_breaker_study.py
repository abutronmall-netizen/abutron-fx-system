#!/usr/bin/env python3
"""Donchian-55 H1 breaker-block retest entry - TEST ONLY (David t609u, 11 Dec 2026). Computes only, applies nothing.
Baseline = donchian_breakout-a26b0663 signals WITH the H4-trend fix, market entry at the breakout H1 close, original SL/TP.
Breaker block definitions (objective):
  A_h1 / A_m15: scan back from the breakout bar (H1) or the last M15 bar of the breakout hour; skip bars of the breakout colour,
     the first opposite-colour candle found (max 12 bars back) is the block = the last opposite candle before the impulse.
  B_level_h1: the H1 candle that printed the broken 55-bar extreme (the swept swing that flipped); long: bar with the highest high
     in the 55 bars before the breakout, short: lowest low.
Zone = candle body (open..close) or full range (low..high). long: edge=zone top, far=zone bottom (short mirrored).
Entry: (edge) limit at edge, (mid) limit at midpoint, (engulf)/(choch): zone touched, then M5 engulfing / CHoCH in the breakout direction
within 12 M5 bars of the touch, entry at that bar close. Wait window N H1 bars (6,12,24). Pending order cancelled if the original TP
price trades before the fill. SL = far side of zone -/+ 0.1 x ATR14(H1). TP: 2R of the NEW risk, or the original breakout TP price.
One position at a time. Cost 0.30 price units (same as the entry study). Missed retest = no trade.
"""
import sys, json, time, datetime as dt
sys.path.insert(0, "/opt/abutron-research-cycle/vendor"); sys.path.insert(0, "/opt/abutron-research-cycle/rc")
import numpy as np
import ros_learner as RL, ros_ledger as LG, ros_fixes as FX, engine as E
SID = "donchian_breakout-a26b0663:XAUUSD"; BUFK = 0.1; HOLD = 12 * 24 * 5
SPLIT = int(dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc).timestamp())
B = RL.Bars(); O, H, Lo, C = B.b5[:, 0], B.b5[:, 1], B.b5[:, 2], B.b5[:, 3]
t15, b15 = E.resample(B.t5, B.b5, 900)
lib = (RL.rj(RL.RC + "/library.json", {}) or {}).get("strategies") or {}
st = dict(lib[SID]); st.setdefault("id", SID)
tc, side, dist, rr = RL.signals_for(st, B)
side, dist, rr = RL.apply_rule(FX.FIXES[SID][0], tc, side, dist, rr, B)
assert len(tc) == len(B.t1) and int(tc[100]) == int(B.t1[100]) + 3600, "H1 alignment"
b1 = B.b1; idx = np.flatnonzero(side != 0)

def block(kind, s, i, tcl):
    if kind == "B":
        a = max(0, i - 55); seg = b1[a:i]
        if not len(seg): return None
        k = a + int(np.argmax(seg[:, 1]) if s == 1 else np.argmin(seg[:, 2])); o, c, h, l = b1[k, 0], b1[k, 3], b1[k, 1], b1[k, 2]
        return o, c, h, l
    if kind == "A15":
        arr = b15; m = int(np.searchsorted(t15 + 900, tcl, side="right") - 1)
    else: arr = b1; m = i
    seen = False
    for k in range(m, max(1, m - 12), -1):
        o, c = arr[k, 0], arr[k, 3]; d = (c > o) if s == 1 else (c < o)
        if d: seen = True
        elif seen and ((c < o) if s == 1 else (c > o)): return o, c, arr[k, 1], arr[k, 2]
    return None

def first_touch(s, a, b, lim, away=False):
    if b <= a: return None
    pull = (s == 1) != away          # pullback direction (towards the zone) unless away=True (towards the TP)
    seg = Lo[a:b] if pull else H[a:b]; m = (seg <= lim) if pull else (seg >= lim)
    return a + int(np.argmax(m)) if m.any() else None

def confirm(s, kt, SL, endk, kind):
    for k in range(kt + 1, min(len(C) - 2, kt + 13, endk + 13)):
        if (Lo[k] <= SL) if s == 1 else (H[k] >= SL): return None
        if kind == "engulf":
            hit = (C[k] > O[k] and C[k-1] < O[k-1] and C[k] >= O[k-1] and O[k] <= C[k-1]) if s == 1 else (C[k] < O[k] and C[k-1] > O[k-1] and C[k] <= O[k-1] and O[k] >= C[k-1])
        else: hit = (C[k] > H[k-5:k].max()) if s == 1 else (C[k] < Lo[k-5:k].min())
        if hit: return k
    return None

def run(kind, zone, entry, N, tp):
    busy = -1; res = []; sigs = 0; rk = []
    for i in idx:
        j0 = int(np.searchsorted(B.t5 + 300, tc[i], side="right") - 1)
        if j0 < 60 or j0 >= len(C) - 3 or j0 <= busy: continue
        sigs += 1; s = int(side[i]); d = float(dist[i]); R0 = float(rr[i]); e0 = float(C[j0]); T0 = e0 + s * R0 * d
        if kind == "base":
            L = e0 - s * d; r = LG.sim(B, j0 + 1, s, e0, L, T0, HOLD)
            if r: busy = j0 + 1 + r[2]; res.append((int(B.t5[j0]), r[0], r[1])); rk.append(1.0)
            continue
        z = block(kind, s, int(i), int(tc[i]))
        if z is None: continue
        o, c, h, l = z; zt, zb = (max(o, c), min(o, c)) if zone == "body" else (h, l)
        a1 = B.a1[int(i)]; buf = BUFK * (a1 if np.isfinite(a1) else d)
        edge, far = (zt, zb) if s == 1 else (zb, zt); SL = far - s * buf
        lim = edge if entry in ("edge", "engulf", "choch") else (zt + zb) / 2
        if (e0 - lim) * s <= 0 or (lim - SL) * s <= 0: continue
        a, b = j0 + 1, min(len(C) - 3, j0 + 1 + N * 12)
        cancel = first_touch(s, a, b, T0, away=True) if tp == "orig" else None
        kt = first_touch(s, a, b, lim)
        if kt is None or (cancel is not None and cancel <= kt): continue
        if entry in ("engulf", "choch"):
            k = confirm(s, kt, SL, b, entry)
            if k is None: continue
            ep, k0 = float(C[k]), k + 1
            if (ep - SL) * s <= 0: continue
        else: ep, k0 = lim, kt
        risk = abs(ep - SL); T = T0 if tp == "orig" else ep + s * 2 * risk
        if (T - ep) * s <= 0: continue
        r = LG.sim(B, k0, s, ep, SL, T, HOLD)
        if r is None: continue
        busy = k0 + r[2]; res.append((int(B.t5[j0]), r[0], r[1])); rk.append(risk / d)
    return sigs, res, rk

def summ(sigs, res, rk):
    pre = [x for x in res if x[0] < SPLIT]; y = [x for x in res if x[0] >= SPLIT]
    def p(v):
        o = LG.rstats([x[1] for x in v]); m = [x[2] for x in v]; mw = [x[2] for x in v if x[1] > 0]
        if mw: o["median_mae_r_winners"] = round(float(np.median(mw)), 3)
        if m: o["median_mae_r"] = round(float(np.median(m)), 3); o["pct_mae_lt_0_3r"] = round(100.0 * sum(1 for q in m if q < 0.3) / len(m), 1)
        return o
    return dict(signals=sigs, trades=len(res), fill_rate=round(100.0 * len(res) / sigs, 1) if sigs else None, pre2026=p(pre), y2026=p(y), all=p(res),
                median_risk_vs_orig_stop=round(float(np.median(rk)), 2) if rk else None)

def main():
    t0 = time.time(); base = summ(*run("base", None, None, 0, None)); out = {}
    for kind in ("A_h1", "A15", "B_h1"):
        kk = {"A_h1": "A", "A15": "A15", "B_h1": "B"}[kind]
        for zone in ("body", "wick"):
            for entry in ("edge", "mid", "engulf", "choch"):
                for N in (6, 12, 24):
                    for tp in ("2R", "orig"):
                        v = summ(*run(kk, zone, entry, N, tp)); a, y, bp, by = v["pre2026"], v["y2026"], base["pre2026"], base["y2026"]
                        v["pf_up_both"] = bool(a.get("pf") and y.get("pf") and a["pf"] > bp["pf"] and y["pf"] > by["pf"])
                        v["keeps_50pct"] = bool(a.get("trades", 0) >= 0.5 * bp["trades"] and y.get("trades", 0) >= 0.5 * by["trades"])
                        v["validated"] = v["pf_up_both"] and v["keeps_50pct"]
                        out["%s|%s|%s|N%d|TP%s" % (kind, zone, entry, N, tp)] = v
    val = [k for k, v in out.items() if v["validated"]]
    pfu = [k for k, v in out.items() if v["pf_up_both"] and not v["keeps_50pct"]]
    best = sorted(val, key=lambda k: -((out[k]["y2026"]["pf"] or 0) + (out[k]["pre2026"]["pf"] or 0)))[:5]
    RL.wj(RL.OUT + "/d55-breaker-study.json", dict(schema="abutron.d55_breaker_study.v1", generated_at=RL.iso(time.time()), method=__doc__, baseline=base,
                                                  variants=out, validated=val, pf_up_but_fewer_trades=pfu, top_validated=best, applied=False))
    print(json.dumps(dict(runtime_s=round(time.time() - t0, 1), variants=len(out), validated=len(val), pf_up_fewer=len(pfu), top=best)))
if __name__ == "__main__": main()
