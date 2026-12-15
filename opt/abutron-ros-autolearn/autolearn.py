#!/usr/bin/env python3
"""Research OS AUTO-LEARN loop - IC Markets DEMO 9839 / 9310 ONLY (never live, never orders, never positions).

David Walker 12 Dec 2026 14:18 SAST: "it must be a automatic agentic self and machine learning with real time and history
timeframes if the trade idea pass 75 % confidence it must place the trades" + his engulfing confirmation + drop the markets
that keep losing.  Runs as ExecStartPost of abutron-ros-learner-fast.service (every 15 min).

What it does each run
  1. LEARN   - all graded Research OS plans from every account/broker (outcomes.jsonl, read-only, deduped per episode)
               + the demo runner trades graded by the fast learner (trades.json, read-only)
               + M5 history/live bars (m5 / backfill / live / scan csv) resampled to M5, M15, H1, H4, D1.
  2. CALIBRATE - raw confidence bucket -> observed win rate (isotonic, Laplace-smoothed) -> calibration table.
  3. PROPOSE + GATE (honest walk-forward: TRAIN oldest 60 % -> VALIDATE next 20 % -> OUT-OF-SAMPLE newest 20 %):
       a) per-market auto-disable: negative walk-forward expectancy -> disabled
          (rule: total < 0, OOS < 0 and TRAIN or VALIDATE < 0, >= 10 plans, >= 3 per segment).
          Risk-reducing -> promoted after walk-forward; the market keeps being shadow-scored and is re-enabled when its
          forward shadow record since disable is positive (>= 5 plans) AND its newest walk-forward segments are >= 0 / > 0.
          Also disabled when its last >= 4 real demo Research OS trades sum <= -3R.
       b) entry filters (engulfing = exact TA-Lib CDLENGULFING rule on M5 / M15 / both / either; HTF SMA50 alignment on
          H1 / H4 / D1): chosen on TRAIN only, must beat the unfiltered baseline per trade by >= 0.05R on VALIDATE and on
          OOS (>= 5 kept each, keeps >= 20 % of trades) -> SHADOW; then >= 5 forward (post-candidate) plans with
          kept avgR >= baseline -> PROMOTED.  Promoted filters are DEMOTED (rolled back) when >= 8 forward plans show
          kept avgR < baseline - 0.10R; 7-day cooldown.
  4. APPLY   - writes /var/lib/abutron-ros-autolearn/demo-config.json (version N, previous versions kept in versions/),
               every change appended to changes.jsonl with before/after, evidence and the revert command.
HARD BOUNDS: min_conf fixed at 0.75 (David), clamp [0.75, 0.95]; filters from a fixed enum; disabled markets from the known
list; <= 6 changes / 24 h.  Lot sizing, the 35 % owner-risk guard (runner 34 %), stops/targets and every other runner key
are NOT in the config and cannot be changed by this learner (the runner reader ignores any other key).
Revert:  python -B autolearn.py --revert-to <version>   (writes that version back, freezes auto-apply for 24 h)
Kill:    touch /var/lib/abutron-ros-autolearn/FREEZE   (report only, config left as is)  or remove the runner env flag."""
from __future__ import annotations
import sys, os, json, time, tempfile, argparse, datetime as dt, collections
sys.path.insert(0, "/opt/abutron-research-cycle/vendor")
import numpy as np

# David 15 Dec 2026 22:25 SAST "undo this SHADOW RETIRED": per-market auto-disable is OFF. All known markets stay enabled and
# autolearn never disables (or re-enables) them; the walk-forward market stats are still computed and written to report.json.
# Re-enable auto-disable: set MARKET_AUTO_DISABLE = True (or run the backup REVERT.sh).
MARKET_AUTO_DISABLE = False
OUT = os.environ.get("ROS_AL_OUT", "/var/lib/abutron-ros-autolearn")
OUTCOMES = os.environ.get("ROS_AL_OUTCOMES", "/var/lib/abutron-research-os/outcomes.jsonl")
TRADES = os.environ.get("ROS_AL_TRADES", "/var/lib/abutron-research-os/learner/trades.json")
HIST = os.environ.get("ROS_AL_HIST", "/var/lib/abutron-research-cycle/history")
SCAN_BARS = os.environ.get("ROS_AL_SCAN_BARS", "/var/lib/abutron-research-os/bars/ic_markets")
UTC = dt.timezone.utc
SCOPE = "IC_DEMO_9839_9310_ONLY"
KNOWN = ("XAUUSD", "BTCUSD", "EURUSD", "GBPUSD", "AUDUSD", "NZDUSD", "US100", "US30", "US500", "GER40", "XTIUSD")
IC2C = {"XAUUSD.r": "XAUUSD", "DE40": "GER40", "USTEC": "US100"}
DEMO_THRESHOLD = 0.75
BOUND_MIN_CONF = (0.75, 0.95)
ENG = ("ENG_M5", "ENG_M15", "ENG_M5_AND_M15", "ENG_M5_OR_M15")
HTF = ("HTF_H1", "HTF_H4", "HTF_D1")
FILTERS = ENG + HTF
P = {"M5": 300, "M15": 900, "H1": 3600, "H4": 14400, "D1": 86400}
STALE = {"M5": 1800, "M15": 2700, "H1": 259200, "H4": 259200, "D1": 259200}
LOOK = {"M5": 3, "M15": 2}
MIN = dict(mkt_n=10, mkt_seg=3, flt_train_kept=10, flt_seg_kept=5, flt_keep_frac=0.20, flt_edge=0.05, shadow_n=5,
           demote_n=8, demote_margin=0.10, reenable_n=5, cooldown_days=7, demo_n=4, demo_sum=-3.0, max_changes_day=6)
EDGES = (0.0, 0.3, 0.4, 0.5, 0.6, 0.7, 0.75, 0.8, 0.85, 0.9, 1.0001)


def now(): return time.time()
def iso(t): return dt.datetime.fromtimestamp(int(t), UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
def ts(s): return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()
def rj(p, d=None):
    try: return json.load(open(p))
    except (OSError, ValueError): return d
def wj(p, obj):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(p), prefix=".al-")
    with os.fdopen(fd, "w") as f: json.dump(obj, f, indent=1, default=str)
    os.chmod(tmp, 0o644); os.replace(tmp, p)
def jl(p):
    out = []
    try:
        for line in open(p, errors="replace"):
            try: out.append(json.loads(line))
            except ValueError: pass
    except OSError: pass
    return out
def stats(rs):
    n = len(rs)
    if not n: return {"n": 0, "wr": None, "avg_r": None, "sum_r": 0.0}
    return {"n": n, "wr": round(sum(1 for r in rs if r > 0) / n, 3), "avg_r": round(sum(rs) / n, 3), "sum_r": round(sum(rs), 2)}


# ------------------------------------------------------------------ data
def load_rows():
    seen, out = set(), []
    for r in jl(OUTCOMES):
        if r.get("result") not in ("TP", "SL", "EXPIRED") or r.get("r") is None: continue
        k = (r.get("broker"), r.get("episode_id") or r.get("plan_id"))
        if k in seen: continue
        d = str(r.get("direction", "")).upper()
        if d not in ("BUY", "SELL"): continue
        try: t = ts(r["scan_at"])
        except (KeyError, TypeError, ValueError): continue
        seen.add(k)
        out.append({"key": "%s|%s" % k, "t": t, "sym": r.get("symbol"), "side": 1 if d == "BUY" else -1,
                    "conf": float(r.get("confidence") or 0), "r": float(r["r"]), "broker": r.get("broker")})
    out.sort(key=lambda x: x["t"])
    return out


_B = {}
def bars(sym, t_from):
    """{tf: (T, o, h, l, c, E)} from M5 sources (newest source wins on duplicate bar times); E = engulfing +1/-1/0."""
    if sym in _B: return _B[sym]
    ts_, xs = [], []
    try:
        a = np.loadtxt(os.path.join(SCAN_BARS, sym + "-M5.csv"), delimiter=",", ndmin=2)
        if a.size: ts_.append(a[:, 0].astype(np.int64)); xs.append(a[:, 1:5].astype(float))
    except (OSError, ValueError): pass
    for f in ("live_m5_%s.npz", "backfill_m5_%s.npz", "m5_%s.npz"):
        try:
            z = np.load(os.path.join(HIST, f % sym)); t = z["t"].astype(np.int64); k = t >= t_from
            ts_.append(t[k]); xs.append(z["a"][:, :4].astype(float)[k])
        except (OSError, KeyError, ValueError): pass
    if not ts_: _B[sym] = None; return None
    t = np.concatenate(ts_); x = np.concatenate(xs)
    ok = np.isfinite(x).all(1) & (x[:, 0] > 0) & (t >= t_from); t, x = t[ok], x[ok]
    if len(t) < 100: _B[sym] = None; return None
    o = np.argsort(t, kind="stable"); t, x = t[o], x[o]; u = np.r_[True, np.diff(t) > 0]; t, x = t[u], x[u]
    res = {}
    for tf, sec in P.items():
        b = t // sec * sec
        idx = np.r_[0, np.nonzero(np.diff(b))[0] + 1]
        bo = x[idx, 0]; bh = np.maximum.reduceat(x[:, 1], idx); bl = np.minimum.reduceat(x[:, 2], idx)
        bc = x[np.r_[idx[1:] - 1, len(x) - 1], 3]
        res[tf] = (b[idx], bo, bh, bl, bc, engulf(bo, bc))
    res["last_t"] = int(t[-1]) + 300
    _B[sym] = res
    return res


def engulf(o, c):
    """Exact TA-Lib CDLENGULFING (0.6+/0.8.4) rule, verified 100 % equal on 5 symbols: candle colour = close >= open."""
    o1, c1 = np.r_[np.nan, o[:-1]], np.r_[np.nan, c[:-1]]
    w, w1 = c >= o, c1 >= o1
    bull = w & ~w1 & (((c >= o1) & (o < c1)) | ((c > o1) & (o <= c1)))
    bear = ~w & w1 & (((o >= c1) & (c < o1)) | ((o > c1) & (c <= o1)))
    e = np.where(bull, 1, np.where(bear, -1, 0)); e[0] = 0
    return e


def feats(B, t, side):
    """Filter flags at scan time t using only bars CLOSED by t. None = cannot evaluate (stale/missing)."""
    out = {}
    def last(tf):
        T = B[tf][0]; j = int(np.searchsorted(T + P[tf], t, side="right")) - 1
        if j < 0 or t - (T[j] + P[tf]) > STALE[tf]: return None
        return j
    eng = {}
    for tf in ("M5", "M15"):
        j = last(tf)
        if j is None or j < LOOK[tf]: eng[tf] = None; continue
        eng[tf] = bool((B[tf][5][j - LOOK[tf] + 1:j + 1] == side).any())
    m5, m15 = eng["M5"], eng["M15"]
    out["ENG_M5"], out["ENG_M15"] = m5, m15
    out["ENG_M5_AND_M15"] = None if m5 is None or m15 is None else (m5 and m15)
    out["ENG_M5_OR_M15"] = None if m5 is None or m15 is None else (m5 or m15)
    for tf in ("H1", "H4", "D1"):
        j = last(tf)
        if j is None or j < 49: out["HTF_" + tf] = None; continue
        c = B[tf][4]; sma = float(c[j - 49:j + 1].mean())
        out["HTF_" + tf] = bool(side * (c[j] - sma) > 0)
    return out


def attach_feats(rows):
    cache = rj(os.path.join(OUT, "feature-cache.json"), {}) or {}
    need = collections.defaultdict(list)
    for r in rows:
        if r["key"] in cache: r["f"] = cache[r["key"]]
        elif r["sym"] in KNOWN: need[r["sym"]].append(r)
    t_from = int(min((r["t"] for r in rows), default=now()) - 120 * 86400)
    for sym, rs in need.items():
        B = bars(sym, t_from)
        for r in rs:
            if B is None: r["f"] = {}; continue
            r["f"] = feats(B, r["t"], r["side"])
            if B["last_t"] >= r["t"]: cache[r["key"]] = r["f"]
    for r in rows: r.setdefault("f", {})
    return cache


# ------------------------------------------------------------------ calibration
def calibration(rows):
    tab = []
    for lo, hi in zip(EDGES[:-1], EDGES[1:]):
        rs = [r for r in rows if lo <= r["conf"] < hi]
        ic = [r["r"] for r in rs if r["broker"] == "ic_markets"]
        s = stats([r["r"] for r in rs]); w = sum(1 for r in rs if r["r"] > 0)
        tab.append(dict(bucket="%.2f-%.2f" % (lo, min(hi, 1.0)), lo=lo, hi=min(hi, 1.0), wins=w, laplace=(w + 1) / (s["n"] + 2), **s,
                        ic_only=stats(ic)))
    # isotonic (pool adjacent violators) on the Laplace win rate, weighted by n+2
    blocks = [[t["laplace"], t["n"] + 2, [i]] for i, t in enumerate(tab)]
    i = 0
    while i < len(blocks) - 1:
        if blocks[i][0] > blocks[i + 1][0]:
            a, b = blocks[i], blocks[i + 1]
            blocks[i] = [(a[0] * a[1] + b[0] * b[1]) / (a[1] + b[1]), a[1] + b[1], a[2] + b[2]]; del blocks[i + 1]
            i = max(i - 1, 0)
        else: i += 1
    for v, _, ids in blocks:
        for j in ids: tab[j]["calibrated_win_p"] = round(v, 3)
    for t in tab: t["laplace"] = round(t["laplace"], 3)
    return tab


# ------------------------------------------------------------------ walk-forward helpers
def split3(rs):
    n = len(rs); a, b = int(n * 0.6), int(n * 0.8)
    return rs[:a], rs[a:b], rs[b:]


def market_eval(rows, sym, state_m, demo_trades):
    rs = [r for r in rows if r["sym"] == sym]
    tr, va, oo = split3(rs)
    ev = {"all": stats([r["r"] for r in rs]), "train": stats([r["r"] for r in tr]), "validate": stats([r["r"] for r in va]),
          "oos": stats([r["r"] for r in oo])}
    cur = (state_m or {}).get("status", "enabled")
    neg = lambda s: s["n"] >= MIN["mkt_seg"] and s["avg_r"] < 0
    # "keeps losing": total < 0, newest (OOS) segment negative, and at least one older segment (TRAIN or VALIDATE) negative
    wf_neg = (ev["all"]["n"] >= MIN["mkt_n"] and ev["all"]["sum_r"] < 0 and neg(ev["oos"])
              and (neg(ev["validate"]) or neg(ev["train"])))
    dt_ = [t for t in demo_trades if t["sym"] == sym][-MIN["demo_n"]:]
    demo_bad = len(dt_) >= MIN["demo_n"] and sum(t["r"] for t in dt_) <= MIN["demo_sum"]
    ev["demo_last"] = stats([t["r"] for t in dt_])
    want, why = cur, "unchanged"
    if cur == "enabled" and (wf_neg or demo_bad):
        want = "disabled"
        why = ("WF_NEGATIVE train %s / validate %s / oos %s" % (ev["train"]["avg_r"], ev["validate"]["avg_r"], ev["oos"]["avg_r"])
               if wf_neg else "DEMO_LIVE_LOSSES last %d sum %.2fR" % (len(dt_), sum(t["r"] for t in dt_)))
    elif cur == "disabled":
        since = float(state_m.get("since_t") or 0)
        fwd = [r["r"] for r in rs if r["t"] > since]
        ev["forward_since_disable"] = stats(fwd)
        fs = ev["forward_since_disable"]
        if (fs["n"] >= MIN["reenable_n"] and fs["avg_r"] > 0 and ev["oos"]["n"] >= MIN["mkt_seg"] and ev["oos"]["avg_r"] > 0
                and (ev["validate"]["n"] < MIN["mkt_seg"] or ev["validate"]["avg_r"] >= 0) and not demo_bad):
            want, why = "enabled", "RECOVERED forward %s avgR over %d shadow plans, oos %s" % (fs["avg_r"], fs["n"], ev["oos"]["avg_r"])
    ev["status_now"], ev["wanted"], ev["why"] = cur, want, why
    return ev


def filter_wf(rows, f):
    rs = [r for r in rows if r["f"].get(f) is not None]
    out = {"evaluable": len(rs)}
    for name, seg in zip(("train", "validate", "oos"), split3(rs)):
        base = [r["r"] for r in seg]; kept = [r["r"] for r in seg if r["f"][f]]
        sb, sk = stats(base), stats(kept)
        out[name] = {"base": sb, "kept": sk, "keep_frac": round(len(kept) / len(base), 3) if base else None,
                     "edge": round(sk["avg_r"] - sb["avg_r"], 3) if kept and base else None}
    return out


def fwd_cmp(rows, f, since):
    rs = [r for r in rows if r["t"] > since and r["f"].get(f) is not None]
    return stats([r["r"] for r in rs]), stats([r["r"] for r in rs if r["f"][f]])


def filter_gate(rows, st):
    """Returns (wf table, list of status transitions). st = state['filters'] {slot: {...}}."""
    table = {f: filter_wf(rows, f) for f in FILTERS}
    events = []
    t_now = now()
    for slot, group in (("engulf", ENG), ("htf", HTF)):
        s = st.setdefault(slot, {"status": "off"})
        if s["status"] == "promoted":
            b, k = fwd_cmp(rows, s["filter"], s["promoted_t"])
            s["forward"] = {"base": b, "kept": k}
            if k["n"] >= MIN["demote_n"] and k["avg_r"] < b["avg_r"] - MIN["demote_margin"]:
                events.append((slot, "promoted", "demoted", s["filter"], "forward kept %s < base %s - %.2f" % (k["avg_r"], b["avg_r"], MIN["demote_margin"])))
                st[slot] = {"status": "off", "cooldown_until": t_now + MIN["cooldown_days"] * 86400, "last": s["filter"]}
            continue
        if s["status"] == "shadow":
            b, k = fwd_cmp(rows, s["filter"], s["shadow_t"])
            s["forward"] = {"base": b, "kept": k}
            if k["n"] >= MIN["shadow_n"] and k["avg_r"] >= b["avg_r"]:
                events.append((slot, "shadow", "promoted", s["filter"], "forward kept %s >= base %s over %d plans" % (k["avg_r"], b["avg_r"], k["n"])))
                st[slot] = dict(s, status="promoted", promoted_t=t_now)
            elif k["n"] >= MIN["shadow_n"] and k["avg_r"] < b["avg_r"] - MIN["demote_margin"]:
                events.append((slot, "shadow", "rejected", s["filter"], "forward kept %s < base %s" % (k["avg_r"], b["avg_r"])))
                st[slot] = {"status": "off", "cooldown_until": t_now + MIN["cooldown_days"] * 86400, "last": s["filter"]}
            continue
        if t_now < float(s.get("cooldown_until") or 0):
            continue
        best = None
        for f in group:                          # selection on TRAIN only
            tr = table[f]["train"]
            if tr["kept"]["n"] >= MIN["flt_train_kept"] and (tr["keep_frac"] or 0) >= MIN["flt_keep_frac"] and (tr["edge"] or -9) >= MIN["flt_edge"]:
                if best is None or tr["edge"] > table[best]["train"]["edge"]: best = f
        if best is None:
            s["last_check"] = "no filter beats baseline on TRAIN"; continue
        ok = all(table[best][seg]["kept"]["n"] >= MIN["flt_seg_kept"] and (table[best][seg]["edge"] or -9) >= MIN["flt_edge"]
                 for seg in ("validate", "oos"))
        if ok:
            events.append((slot, "off", "shadow", best, "WF pass: edge train %s validate %s oos %s" % tuple(table[best][x]["edge"] for x in ("train", "validate", "oos"))))
            st[slot] = {"status": "shadow", "filter": best, "shadow_t": t_now, "wf": table[best]}
        else:
            s["last_check"] = "%s best on TRAIN (edge %s) but failed VALIDATE/OOS" % (best, table[best]["train"]["edge"])
    return table, events


def demo_trades():
    d = rj(TRADES, {}) or {}
    out = []
    for acct, ts_ in (d.get("trades") or {}).items() if isinstance(d.get("trades"), dict) else []:
        for t in ts_:
            if t.get("strategy") != "research_os_main" or not t.get("closed") or t.get("r") is None: continue
            out.append({"sym": IC2C.get(t.get("symbol"), t.get("symbol")), "r": float(t["r"]), "t": float(t.get("t") or 0)})
    out.sort(key=lambda x: x["t"])
    return out


# ------------------------------------------------------------------ config / changes
def build_config(state, calib, version):
    filters = [s["filter"] for s in state["filters"].values() if s.get("status") == "promoted" and s.get("filter") in FILTERS]
    dis = sorted(m for m, v in state["markets"].items() if v.get("status") == "disabled" and m in KNOWN) if MARKET_AUTO_DISABLE else []
    mc = min(max(DEMO_THRESHOLD, BOUND_MIN_CONF[0]), BOUND_MIN_CONF[1])
    return {"schema": "abutron.ros_autolearn.demo_config.v1", "scope": SCOPE, "version": version, "generated_at": iso(now()),
            "min_conf": mc, "disabled_markets": dis, "enabled_markets": [m for m in KNOWN if m not in dis], "filters": filters,
            "calibration": [[t["lo"], t["hi"], t["calibrated_win_p"]] for t in calib],
            "bounds": {"min_conf": list(BOUND_MIN_CONF), "filters_enum": list(FILTERS), "markets_enum": list(KNOWN),
                       "not_controllable": ["lot sizing / lot ladder", "owner-risk guard 35 % (runner 34 %)", "stops / targets",
                                            "max open / trades per day", "live accounts"]}}


def sig(c): return json.dumps({k: c.get(k) for k in ("min_conf", "disabled_markets", "filters")}, sort_keys=True)


def log_changes(old, new, evidence, note=""):
    rows = []
    for k in ("min_conf", "disabled_markets", "filters"):
        if (old or {}).get(k) != new.get(k):
            rows.append({"at": iso(now()), "key": k, "before": (old or {}).get(k), "after": new.get(k),
                         "version_before": (old or {}).get("version"), "version_after": new["version"], "evidence": evidence, "note": note,
                         "revert": ("/opt/abutron-research-os/venv/bin/python -B /opt/abutron-ros-autolearn/autolearn.py --revert-to %s" % old.get("version")) if old
                         else "initial config: delete /var/lib/abutron-ros-autolearn/demo-config.json (runner falls back to the env book) or run the backup REVERT.sh"})
    with open(os.path.join(OUT, "changes.jsonl"), "a") as f:
        for r in rows: f.write(json.dumps(r, default=str) + "\n")
    return rows


def write_version(cfg):
    wj(os.path.join(OUT, "versions", "v%d.json" % cfg["version"]), cfg)
    wj(os.path.join(OUT, "demo-config.json"), cfg)


def revert_to(v):
    old = rj(os.path.join(OUT, "versions", "v%s.json" % v))
    if not old or old.get("scope") != SCOPE: sys.exit("no such version %s" % v)
    cur = rj(os.path.join(OUT, "demo-config.json"), {}) or {}
    st = rj(os.path.join(OUT, "state.json"), {}) or {}
    new = dict(old, version=int(st.get("version", cur.get("version", 0))) + 1, generated_at=iso(now()), reverted_from=cur.get("version"))
    if not MARKET_AUTO_DISABLE:
        new["disabled_markets"] = []; new["enabled_markets"] = list(KNOWN)
    write_version(new)
    log_changes(cur, new, "manual revert to v%s" % v, note="REVERT")
    st["version"] = new["version"]; st["freeze_until"] = now() + 86400
    st["markets"] = {m: ({"status": "disabled", "since_t": now(), "why": "revert"} if m in new["disabled_markets"] else {"status": "enabled"}) for m in KNOWN}
    st.setdefault("filters", {})
    for slot, grp in (("engulf", ENG), ("htf", HTF)):
        f = next((x for x in new["filters"] if x in grp), None)
        st["filters"][slot] = {"status": "promoted", "filter": f, "promoted_t": now()} if f else {"status": "off", "cooldown_until": now() + 86400}
    wj(os.path.join(OUT, "state.json"), st)
    print("reverted to v%s as v%s; auto-apply frozen 24h" % (v, new["version"]))


# ------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--revert-to"); ap.add_argument("--report-only", action="store_true")
    a = ap.parse_args()
    os.makedirs(os.path.join(OUT, "versions"), exist_ok=True)
    if a.revert_to: return revert_to(a.revert_to)
    t0 = now()
    rows = load_rows()
    cache = attach_feats(rows)
    calib = calibration(rows)
    st = rj(os.path.join(OUT, "state.json"), {}) or {}
    st.setdefault("markets", {}); st.setdefault("filters", {}); st.setdefault("version", 0)
    frozen = os.path.exists(os.path.join(OUT, "FREEZE")) or now() < float(st.get("freeze_until") or 0) or a.report_only
    work = json.loads(json.dumps(st))
    dtr = demo_trades()
    mk, events = {}, []
    for m in KNOWN:
        ev = market_eval(rows, m, work["markets"].get(m), dtr)
        mk[m] = ev
        if not MARKET_AUTO_DISABLE:
            ev["wanted_by_rule"] = ev["wanted"]
            if ev["status_now"] != "enabled":
                events.append(("market:" + m, ev["status_now"], "enabled", m, "MARKET_AUTO_DISABLE_OFF (David 15 Dec 2026 22:25 SAST)"))
            work["markets"][m] = {"status": "enabled", "since_t": now(), "why": "MARKET_AUTO_DISABLE_OFF"}
            ev["wanted"] = "enabled"
        elif ev["wanted"] != ev["status_now"]:
            events.append(("market:" + m, ev["status_now"], ev["wanted"], m, ev["why"]))
            work["markets"][m] = {"status": ev["wanted"], "since_t": now(), "why": ev["why"]}
        else:
            work["markets"].setdefault(m, {"status": ev["status_now"]})
    ftab, fev = filter_gate(rows, work["filters"])
    events += fev
    recent = [c for c in jl(os.path.join(OUT, "changes.jsonl")) if c.get("at") and now() - ts(c["at"]) < 86400 and c.get("note") != "REVERT"]
    cur = rj(os.path.join(OUT, "demo-config.json"))
    applied, deferred = [], False
    if frozen:
        deferred = "FROZEN"
    elif len(recent) >= MIN["max_changes_day"] and events:
        deferred = "RATE_LIMIT"
    if not deferred:
        st = work
        new = build_config(st, calib, int(st["version"]) + 1)
        if cur is None or sig(cur) != sig(new):
            st["version"] = new["version"]; write_version(new)
            applied = log_changes(cur, new, [list(e) for e in events] or "initial", note="INITIAL" if cur is None else "")
        elif cur is not None:
            cur["generated_at"] = iso(now()); cur["calibration"] = new["calibration"]; wj(os.path.join(OUT, "demo-config.json"), cur)
        st["events"] = (st.get("events") or [])[-200:] + [[iso(now())] + list(e) for e in events]
        wj(os.path.join(OUT, "state.json"), st)
        wj(os.path.join(OUT, "feature-cache.json"), cache)
    cfg = rj(os.path.join(OUT, "demo-config.json"), {}) or {}
    n75 = [r for r in rows if r["conf"] >= DEMO_THRESHOLD]
    rep = {"schema": "abutron.ros_autolearn.report.v1", "generated_at": iso(now()), "scope": SCOPE, "runtime_s": round(now() - t0, 1),
           "config_version": cfg.get("version"), "min_conf": cfg.get("min_conf"), "disabled_markets": cfg.get("disabled_markets"),
           "filters_promoted": cfg.get("filters"), "deferred": deferred, "events_this_run": [list(e) for e in events], "applied": applied,
           "graded_plans": stats([r["r"] for r in rows]), "plans_at_or_above_threshold": stats([r["r"] for r in n75]),
           "plans_at_or_above_threshold_enabled_markets": stats([r["r"] for r in n75 if r["sym"] in (cfg.get("enabled_markets") or [])]),
           "calibration": calib, "markets": mk, "filter_walk_forward": ftab, "filter_state": st.get("filters"),
           "walk_forward_rule": "chronological TRAIN 60 % / VALIDATE 20 % / OOS 20 %; selection on TRAIN only; promotion needs VALIDATE+OOS, then forward shadow"}
    wj(os.path.join(OUT, "report.json"), rep)
    print(json.dumps({"v": cfg.get("version"), "disabled": cfg.get("disabled_markets"), "filters": cfg.get("filters"),
                      "events": len(events), "deferred": deferred, "rows": len(rows), "s": rep["runtime_s"]}))


if __name__ == "__main__":
    main()
