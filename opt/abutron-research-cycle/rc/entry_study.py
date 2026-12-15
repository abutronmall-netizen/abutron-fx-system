#!/usr/bin/env python3
"""Entry-quality study for the 4 IC 9839 lineup strategies (David t608u, 11 Dec 2026). RESEARCH ONLY - applies nothing.
Baseline = strategy signals WITH the 4 approved fixes (ros_fixes). Variants change only the ENTRY; SL stays at the original
structural level, TP stays at the original target price. Missed fill = no trade. One position at a time per strategy.
Validation: PF up in 2022-2025 AND in 2026 (held out) vs baseline, keeping >= 50% of baseline trades in both.
Writes /var/lib/abutron-research-os/learner/entry-study.json
"""
import sys, os, json, time, datetime as dt
sys.path.insert(0, "/opt/abutron-research-cycle/vendor"); sys.path.insert(0, "/opt/abutron-research-cycle/rc")
import numpy as np
import ros_learner as RL, ros_ledger as LG, ros_fixes as FX, engine as E

SPLIT = int(dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc).timestamp())
HOLD = 12 * 24 * 5
B = RL.Bars(); H, Lo, O, C = B.b5[:, 1], B.b5[:, 2], B.b5[:, 0], B.b5[:, 3]
t15, b15 = E.resample(B.t5, B.b5, 900)
lib = (RL.rj(RL.RC + "/library.json", {}) or {}).get("strategies") or {}

def touch(s, k, lim): return (Lo[k] <= lim) if s == 1 else (H[k] >= lim)
def wait_fill(s, j0, lim, N, L):
    for k in range(j0 + 1, min(len(C), j0 + 1 + N)):
        if touch(s, k, L) and not touch(s, k, lim): return None
        if touch(s, k, lim): return k, lim
    return None
def ok_between(s, L, x, e0): return (x - L) * s > 0 and (e0 - x) * s > 0

def v_market(s, j0, e0, L, rng, tc): return j0 + 1, e0
def mk_pb(f, N):
    def v(s, j0, e0, L, rng, tc):
        lim = e0 - s * f * rng
        return wait_fill(s, j0, lim, N, L) if ok_between(s, L, lim, e0) else None
    return v
def v_fvg_m5(s, j0, e0, L, rng, tc):
    for k in range(j0, max(2, j0 - 12), -1):
        if s == 1 and Lo[k] > H[k - 2]: mid = (Lo[k] + H[k - 2]) / 2
        elif s == -1 and H[k] < Lo[k - 2]: mid = (H[k] + Lo[k - 2]) / 2
        else: continue
        return wait_fill(s, j0, mid, 12, L) if ok_between(s, L, mid, e0) else None
    return None
def v_ob_m5(s, j0, e0, L, rng, tc):
    for k in range(j0, max(1, j0 - 12), -1):
        if (s == 1 and C[k] < O[k]) or (s == -1 and C[k] > O[k]):
            lim = O[k]
            return wait_fill(s, j0, lim, 12, L) if ok_between(s, L, lim, e0) else None
    return None
def mk_confirm(kind, N=6):
    def v(s, j0, e0, L, rng, tc):
        for k in range(j0 + 1, min(len(C) - 1, j0 + 1 + N)):
            if touch(s, k, L): return None
            if kind == "engulf":
                hit = (C[k] > O[k] and C[k - 1] < O[k - 1] and C[k] >= O[k - 1] and O[k] <= C[k - 1]) if s == 1 else \
                      (C[k] < O[k] and C[k - 1] > O[k - 1] and C[k] <= O[k - 1] and O[k] >= C[k - 1])
            else:
                hit = (C[k] > H[k - 5:k].max()) if s == 1 else (C[k] < Lo[k - 5:k].min())
            if hit: return (k + 1, float(C[k])) if (C[k] - L) * s > 0 else None
        return None
    return v
def v_fvg_m15(s, j0, e0, L, rng, tc):
    m = int(np.searchsorted(t15 + 900, tc, side="right") - 1)
    for q in range(m, max(2, m - 8), -1):
        if s == 1 and b15[q, 2] > b15[q - 2, 1]: mid = (b15[q, 2] + b15[q - 2, 1]) / 2
        elif s == -1 and b15[q, 1] < b15[q - 2, 2]: mid = (b15[q, 1] + b15[q - 2, 2]) / 2
        else: continue
        return wait_fill(s, j0, mid, 12, L) if ok_between(s, L, mid, e0) else None
    return None

VARIANTS = {"baseline_market": v_market, "pullback_25pct_6bars": mk_pb(0.25, 6), "pullback_38pct_6bars": mk_pb(0.382, 6), "pullback_50pct_6bars": mk_pb(0.5, 6),
            "pullback_25pct_12bars": mk_pb(0.25, 12), "pullback_38pct_12bars": mk_pb(0.382, 12), "pullback_50pct_12bars": mk_pb(0.5, 12),
            "m5_fvg_mid_limit": v_fvg_m5, "m5_order_block_limit": v_ob_m5, "m5_engulf_confirm": mk_confirm("engulf"), "m5_choch_confirm": mk_confirm("choch"),
            "m15_fvg_mid_limit": v_fvg_m15}

def tf_sec(st):
    f = st["family"]
    if f.startswith("mtf_"): return 900
    if f.startswith("lineup_") or f == "session_range": return 300
    return E.TF.get(st["params"].get("tf"), 3600)

def run(sid):
    st = dict(lib[sid]); st.setdefault("id", sid)
    tc, side, dist, rr = RL.signals_for(st, B)
    side, dist, rr = RL.apply_rule(FX.FIXES[sid][0], tc, side, dist, rr, B)
    tf = tf_sec(st); idx = np.flatnonzero(side != 0)
    out = {}
    for name, fn in VARIANTS.items():
        busy = -1; res = []; sigs = 0
        for i in idx:
            j0 = int(np.searchsorted(B.t5 + 300, tc[i], side="right") - 1)
            if j0 < 10 or j0 >= len(C) - 2 or j0 <= busy: continue
            sigs += 1
            s = int(side[i]); d = float(dist[i]); R = float(rr[i]); e0 = float(C[j0]); L = e0 - s * d; T = e0 + s * R * d
            nb = max(1, tf // 300); rng = float(H[max(0, j0 - nb + 1):j0 + 1].max() - Lo[max(0, j0 - nb + 1):j0 + 1].min())
            f = fn(s, j0, e0, L, rng, int(tc[i]))
            if not f: continue
            k0, ep = f
            r = LG.sim(B, k0, s, ep, L, T, HOLD)
            if r is None: continue
            busy = k0 + r[2]; res.append((int(B.t5[j0]), r[0], r[1]))
        pre = [x for x in res if x[0] < SPLIT]; y26 = [x for x in res if x[0] >= SPLIT]
        out[name] = dict(signals=sigs, fill_rate=round(100.0 * len(res) / sigs, 1) if sigs else None,
                         pre2026=LG.rstats([x[1] for x in pre], [x[2] for x in pre]), y2026=LG.rstats([x[1] for x in y26], [x[2] for x in y26]),
                         mae_r_2026_winners=LG._q([x[2] for x in y26 if x[1] > 0]), mae_r_2026_losers=LG._q([x[2] for x in y26 if x[1] <= 0]))
    b = out["baseline_market"]
    for name, v in out.items():
        if name == "baseline_market": continue
        ok = all([v["pre2026"].get("pf") and b["pre2026"].get("pf") and v["pre2026"]["pf"] > b["pre2026"]["pf"],
                  v["y2026"].get("pf") and b["y2026"].get("pf") and v["y2026"]["pf"] > b["y2026"]["pf"],
                  v["pre2026"].get("trades", 0) >= 0.5 * b["pre2026"].get("trades", 0), v["y2026"].get("trades", 0) >= 0.5 * b["y2026"].get("trades", 0)])
        v["validated"] = bool(ok)
    cand = [n for n, v in out.items() if v.get("validated")]
    best = max(cand, key=lambda n: (out[n]["y2026"]["pf"] or 0) + (out[n]["pre2026"]["pf"] or 0)) if cand else None
    return dict(fix_baseline=FX.FIXES[sid][1], variants=out, best_validated=best)

def main():
    t0 = time.time(); res = {}
    for sid in FX.FIXES:
        try: res[sid] = run(sid)
        except Exception as exc: res[sid] = {"error": "%s: %s" % (type(exc).__name__, str(exc)[:200])}  # noqa: BLE001
    RL.wj(RL.OUT + "/entry-study.json", dict(schema="abutron.entry_study.v1", generated_at=RL.iso(time.time()), method=__doc__, results=res, applied=False))
    print(json.dumps(dict(runtime_s=round(time.time() - t0, 1), best={k: v.get("best_validated") for k, v in res.items()}, errors=[k for k, v in res.items() if "error" in v])))

if __name__ == "__main__":
    main()
