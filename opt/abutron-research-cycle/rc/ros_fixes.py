"""Validated loss fixes - David t607u, 11 Dec 2026 02:07 SAST - IC 9839 DEMO lineup only.
Same rules as ros_learner.apply_rule (selftest, PF up on 2022-2025 AND 2026 held out, >= 50% of trades kept).
Used by lineup_signals.py and mtf_signals.py (plan files read only by the 9839 runner via ABUTRON_RC_PLANS_EXTRA),
and by the 9839 runner gate (ABUTRON_RC_FIX_H4_IDS) for donchian_breakout-a26b0663, whose plans live in the shared
strategy-plans.json. Kill switch: RC_FIXES_OFF=1 in the writer env, or remove ABUTRON_RC_FIX_H4_IDS from the 9839 env.
"""
import os, sys, json, time, datetime as dt
sys.path.insert(0, "/opt/abutron-research-cycle/vendor"); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
import engine as E
import mtf_backtest as BT
import structure_trend as ST

APPROVED = "David t607u 11 Dec 2026 02:07 SAST"
FIXES = {
    "lineup_williams-c1b:XAUUSD": ("AGAINST_H4_TREND", "skip signals against the H4 EMA200 trend"),
    "donchian_breakout-a26b0663:XAUUSD": ("AGAINST_H4_TREND", "skip signals against the H4 EMA200 trend"),
    "mtf_momentum-a1496e46:XAUUSD": ("SESSION_LONDON", "skip entries in the LONDON session (07-12 UTC)"),
    "lineup_session-asia0712:XAUUSD": ("STOPPED_THEN_TARGET_HIT_48H", "stop x2.0 with the same TP price distance"),
}
# H4 trend gate per strategy (David 11 Dec 2026 12:08 SAST "FIX THIS 2 ... PROBLEMS NOW": EMA200 lags). Backtested on the corrected
# (gap-filled, stale-free) XAUUSD M5 history, 2022-2025 in-sample / 2026 held out (/root/backups/... trend-gate report):
#   ema200        sign(close - EMA200) on closed H4 (the old gate)
#   structure     H4 swing structure (structure_trend.py): HH+HL = up, LH+LL = down, else neutral
#   structure_ema structure, with the EMA200 sign used only while structure is neutral
# A trade is skipped only when trend * side < 0 ("not down" for buys). Revert all: RC_TREND_MODE=ema200.
TREND_MODE = {
    "donchian_breakout-a26b0663:XAUUSD": "structure",       # 2026: 71 tr PF 1.66 +25.3R vs EMA200 71 tr PF 1.55 +21.8R
    "pullback_fvg_buy-4e9dfb77:XAUUSD": "structure_ema",    # 2026: 70 tr PF 1.42 +19.8R vs 49 tr PF 1.57 +18.0R; 2022-25 +62.9R vs +53.2R
    "lineup_williams-c1b:XAUUSD": "ema200",                 # kept: structure 2026 +10.9R / hybrid +18.0R (2022-25 +48R) vs EMA200 +18.6R (+74.8R)
}
MODES = ("ema200", "structure", "structure_ema")
def mode_for(sid=None):
    g = os.environ.get("RC_TREND_MODE", "").strip()
    if g in MODES: return g
    return TREND_MODE.get(sid, "ema200")

SIDECAR = os.environ.get("RC_H4_TREND_FILE", "/var/lib/abutron-research-cycle/rc-h4-trend-XAUUSD.json")
_C = {}

def iso(t): return dt.datetime.fromtimestamp(int(t), dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def _h4_bars(sym):
    k = ("bars", sym)
    if k not in _C:
        t5, b5 = BT.load(sym)
        _C[k] = E.resample(t5, b5, 14400)
    return _C[k]

def h4_series(sym="XAUUSD", mode="ema200"):
    if sym in _C: return _C[sym]          # a pre-computed (t4, d4) series injected under the plain symbol key overrides every mode
    if (sym, mode) not in _C:
        t4, b4 = _h4_bars(sym)
        e = np.sign(b4[:, 3] - E.ema(b4[:, 3], 200)); e[:200] = 0
        if mode == "structure": d4 = ST.trend(b4).astype(float)
        elif mode == "structure_ema": s = ST.trend(b4).astype(float); d4 = np.where(s != 0, s, e)
        else: d4 = e
        _C[(sym, mode)] = (t4, d4)
    return _C[(sym, mode)]

def h4_trend_at(tc, sym="XAUUSD", sid=None, mode=None):
    """trend sign of the last H4 bar CLOSED at or before tc (same alignment as ros_learner Bars.asof(t4+14400, d4, tc)).
    mode: ema200 | structure | structure_ema; default = mode_for(sid) (ema200 when sid is unknown)."""
    t4, d4 = h4_series(sym, mode or mode_for(sid))
    j = int(np.searchsorted(t4 + 14400, tc, side="right") - 1)
    return (int(d4[j]), int(t4[j] + 14400)) if j >= 0 else (0, None)

def apply(sid, s, tc, d, R):
    """-> (skip_reason or None, stop_distance, r_multiple, note or None)"""
    f = FIXES.get(sid)
    if not f or os.environ.get("RC_FIXES_OFF") == "1": return None, d, R, None
    tag, rule = f
    if tag == "AGAINST_H4_TREND":
        md = mode_for(sid); tr, _ = h4_trend_at(tc, sid=sid)
        if tr * s < 0: return "FIX_SKIP_AGAINST_H4_TREND", d, R, rule if md == "ema200" else rule.replace("EMA200", md.upper())
        return None, d, R, ("H4_EMA200_TREND_%+d_OK" if md == "ema200" else "H4_" + md.upper() + "_TREND_%+d_OK") % tr
    if tag == "SESSION_LONDON":
        hr = (int(tc) % 86400) / 3600.0
        if 7 <= hr < 12: return "FIX_SKIP_LONDON_SESSION_07_12_UTC", d, R, rule
        return None, d, R, "OUTSIDE_LONDON_OK"
    if tag == "STOPPED_THEN_TARGET_HIT_48H":
        return None, d * 2.0, R / 2.0, rule
    return None, d, R, None

def write_sidecar(now=None):
    now = now or time.time()
    sid = "donchian_breakout-a26b0663:XAUUSD"; md = mode_for(sid)
    tr, closed = h4_trend_at(now, sid=sid)
    te, _ = h4_trend_at(now, mode="ema200"); ts_, _ = h4_trend_at(now, mode="structure")
    obj = {"schema": "abutron.rc.h4_trend.v1", "symbol": "XAUUSD", "generated_at": iso(now), "t": int(now),
           "trend": tr, "mode": md, "ema200_trend": te, "structure_trend": ts_,
           "last_closed_h4_utc": iso(closed) if closed else None,
           "rule": {"ema200": "sign(close - EMA200) on closed H4 (M5 archive)", "structure": "H4 swing structure HH+HL=+1 LH+LL=-1 else 0 (M5 archive, gap-filled)",
                    "structure_ema": "H4 swing structure, EMA200 sign while neutral"}[md],
           "used_by": "IC 9839 runner gate ABUTRON_RC_FIX_H4_IDS", "approved": APPROVED}
    tmp = SIDECAR + ".tmp"
    with open(tmp, "w") as fh: json.dump(obj, fh)
    os.replace(tmp, SIDECAR)
    return obj


# ---- Pullback (limit) entries, David 11 Dec 2026 02:46 SAST approval (item B), validated in entry_study.py ----
# signal -> pending limit at e0 - s*f*rng (rng = signal-TF bar range), valid for N M5 bars after the signal bar close.
# SL stays at the original structural level (e0 - s*d), TP at the original target (e0 + s*R*d), after the FIXES above.
# D55 (donchian_breakout-a26b0663) stays a market breakout. Kill switch: RC_PULLBACK_OFF=1 in the writer env.
ENTRY = {
    "lineup_williams-c1b:XAUUSD":     (0.5, 6),
    "mtf_momentum-a1496e46:XAUUSD":   (0.382, 6),
    "lineup_session-asia0712:XAUUSD": (0.382, 6),
}
def pullback_on(sid): return sid in ENTRY and os.environ.get("RC_PULLBACK_OFF", "0") != "1"
def signal_window(sid, default): return max(int(default), ENTRY[sid][1] * 300) if pullback_on(sid) else default
def pullback(sid, s, e0, d, R, rng, tc, now=None):
    """None = not a pullback strategy (market entry). {'_skip': reason} = no trade. Else plan fields to overlay."""
    if not pullback_on(sid): return None
    f, n = ENTRY[sid]
    lim = e0 - s * f * rng; L = e0 - s * d; T = e0 + s * R * d
    if not ((lim - L) * s > 0 and (e0 - lim) * s > 0): return {"_skip": "PULLBACK_LEVEL_INVALID"}
    exp = int(tc) + n * 300
    if now is not None and now > exp: return {"_skip": "PULLBACK_EXPIRED_UNFILLED"}
    sd = abs(lim - L)
    return {"entry": round(lim, 3), "stop": round(L, 3), "target": round(T, 3), "stop_distance": round(sd, 3),
            "r_multiple": round(abs(T - lim) / sd, 3), "rr": round(abs(T - lim) / sd, 3),
            "entry_zone": {"market": round(lim, 3), "pullback": round(L, 3)},
            "rc_limit": round(lim, 3), "rc_limit_expires_t": exp, "rc_limit_expires_utc": iso(exp),
            "rc_entry": {"mode": "pullback_limit", "frac": f, "bars": n, "signal_close": round(e0, 3), "signal_range": round(rng, 3),
                         "approved": "David 11 Dec 2026 02:46 SAST"}}
