"""Research OS FAST learner (DEMO only, never orders, never touches positions or runner config).
David 11 Dec 2026 01:29 SAST (pt605u): "learner every 15m ... read the trade history and correct the lost trades to winners".
Every run (abutron-ros-learner-fast.timer, :03/:18/:33/:48, flock'ed):
  1. GRADE every demo trade on IC 9839 (+ 9310, read-only) from the EA deal history (ABXIC_TRADE_ACCOUNT_V1 DEAL rows,
     cached so history accumulates) joined to the runner's orders.jsonl (REQUEST/ACK -> rc_strategy_id, SL, TP).
     Runner trades get R = net USD / (|entry-SL| x volume x USD-per-point); other magics (CN bot, TG VIP copier) are graded in USD.
  2. LOSS ANALYSIS for every closed losing 9839 trade: session/hour, against H4/D1 EMA200 trend, stop vs ATR14(H1),
     entry at a 24h range extreme, off-peak spread hours, high-impact news window, and counterfactuals on M5 bars
     (breakeven at 1R, TP 1R/1.5R, 1.5x wider stop, stopped-then-target-hit = later exit would have won).
  3. PROPOSALS: a tag shared by >= 5 losses of one strategy -> fixed rule tweak, backtested on 2022-2025 and on 2026;
     "validated" only if PF improves in BOTH periods and trades stay >= 50% in both. Written to proposals.json, NEVER applied.
Outputs: /var/lib/abutron-research-os/learner/{forward.json, loss-analysis.json, proposals.json, state.json, last-run.json}"""
from __future__ import annotations
import sys, os, re, json, time, glob, math, argparse, collections, tempfile, datetime as dt
sys.path.insert(0, "/opt/abutron-research-cycle/vendor"); sys.path.insert(0, "/opt/abutron-research-cycle/rc")
import numpy as np
import engine as E, mtf as M, mtf_backtest as BT

OUT = os.environ.get("ROS_LEARNER_OUT", "/var/lib/abutron-research-os/learner")
RC = "/var/lib/abutron-research-cycle"
NEWS = "/var/lib/abutron-news-filter/calendar.json"
UTC = dt.timezone.utc
Y0 = int(dt.datetime(2026, 1, 1, tzinfo=UTC).timestamp())
MIN_LOSSES = int(os.environ.get("ROS_LEARNER_MIN_LOSSES", "5"))
VPP_DEFAULT = {"XAUUSD": 100.0, "DE40": 1.0, "BTCUSD": 1.0}
ACCTS = ("9839", "9310")
SESS = (("ASIA", 0, 7), ("LONDON", 7, 12), ("NY", 12, 17), ("LATE_NY", 17, 22), ("ROLLOVER", 22, 24))

def iso(t): return dt.datetime.fromtimestamp(int(t), UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
def wj(p, obj):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(p), prefix=".rosl-")
    with os.fdopen(fd, "w") as f: json.dump(obj, f, indent=1, default=str)
    os.chmod(tmp, 0o644); os.replace(tmp, p)
def rj(p, d=None):
    try: return json.load(open(p))
    except (OSError, ValueError): return d
def jl(p):
    out = []
    try:
        for line in open(p, errors="replace"):
            try: out.append(json.loads(line))
            except ValueError: pass
    except OSError: pass
    return out
def ts(s): return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()
def session(t):
    h = (int(t) % 86400) / 3600.0
    return next(n for n, a, b in SESS if a <= h < b)

# ------------------------------------------------------------------ account / deal history
def unit_text(acct):
    txt = ""
    for p in ["/etc/systemd/system/abutron-ic-demo-%s.service" % acct] + sorted(glob.glob("/etc/systemd/system/abutron-ic-demo-%s.service.d/*.conf" % acct)):
        try: txt += "\n#FILE " + os.path.basename(p) + "\n" + open(p).read()
        except OSError: pass
    return txt
def acct_cid(acct):
    m = re.findall(r"ABUTRON_IC_CID=([0-9a-f]{32})", unit_text(acct)); return m[-1] if m else None
def magic_labels(acct):
    lab = {}
    for p in sorted(glob.glob("/etc/systemd/system/abutron-ic-demo-%s.service.d/*.conf" % acct)):
        name = os.path.basename(p).lower()
        try: txt = open(p).read()
        except OSError: continue
        for m in re.findall(r"ABUTRON_IC_IGNORE_MAGICS=([0-9, ]+)", txt):
            for x in re.split(r"[ ,]+", m.strip()):
                if x.isdigit() and int(x) not in lab:
                    lab[int(x)] = "CN_CALLISTO_BOT" if "cn-" in name else ("TG_VIP_COPIER" if "tg-vip" in name else "OTHER_BOT")
    return lab
def read_account(cid):
    p = "/var/lib/private/abutron-client-mt5-%s/terminal/MQL5/Files/ABXIC_TRADE_ACCOUNT_V1.txt" % cid
    lines = [l for l in open(p, encoding="utf-8", errors="replace").read().replace("\r", "").split("\n") if l]
    off = int(round(int(lines[3]) / 1800.0)) * 1800
    rows = [l.split("\t") for l in lines[4:]]
    kv = {r[0]: r[1] for r in rows if len(r) == 2}
    if kv.get("SERVER") != "ICMarketsSC-Demo" or kv.get("TRADE_MODE") != "DEMO":
        raise RuntimeError("NOT_IC_DEMO_ACCOUNT_FILE")
    deals, pos = [], []
    for r in rows:
        if r[0] == "DEAL" and len(r) == 15:
            deals.append(dict(ticket=int(r[1]), t=int(r[2]) - off, sym=r[3], type=int(r[4]), entry=int(r[5]), vol=float(r[6]),
                              price=float(r[7]), profit=float(r[8]), comm=float(r[9]), swap=float(r[10]), fee=float(r[11]),
                              magic=int(r[12]), pos=str(r[13]), order=int(r[14])))
        elif r[0] == "POS" and len(r) == 12:
            pos.append(dict(ticket=int(r[1]), sym=r[2], side=1 if r[3] == "0" else -1, vol=float(r[4]), price=float(r[5]), sl=float(r[6]),
                            tp=float(r[7]), profit=float(r[8]), magic=int(r[9]), t=int(r[10]) - off, pos=str(r[11])))
    return int(kv.get("MAGIC", "0") or 0), deals, pos

def grade_account(acct, state):
    cid = acct_cid(acct); data = "/var/lib/abutron-ic-demo-%s" % acct
    if not cid: raise RuntimeError("NO_CID")
    magic, deals, openpos = read_account(cid)
    cache = state.setdefault("deals", {}).setdefault(acct, {})
    for d in deals: cache[str(d["ticket"])] = d                       # history accumulates across runs (idempotent)
    D = list(cache.values())
    labels = magic_labels(acct); ins_from_ack = True
    req = {}; ack = []
    for e in jl(data + "/orders.jsonl"):
        if e.get("kind") == "REQUEST": req[e.get("request_id")] = e
        elif e.get("kind") == "ACK" and e.get("status") == "FILLED": ack.append(e)
    by_deal = {}; by_order = {}
    for a in ack:
        q = req.get(a.get("request_id")) or {}
        if a.get("deal"): by_deal[int(a["deal"])] = q
        if a.get("order"): by_order[int(a["order"])] = q
    ack_by = {}
    for a in ack:
        for k in ("order", "deal"):
            if a.get(k): ack_by[str(int(a[k]))] = a
    P = collections.OrderedDict()
    for d in sorted(D, key=lambda x: (x["t"], x["ticket"])):
        if d["type"] not in (0, 1): continue                        # balance/credit rows
        P.setdefault(d["pos"], []).append(d)
    open_ids = {p["pos"] for p in openpos}
    trades = []
    for pid, ds in P.items():
        ins = [d for d in ds if d["entry"] == 0]; outs = [d for d in ds if d["entry"] in (1, 3)]
        if not ins and outs and pid in ack_by and ins_from_ack:
            # EA history window no longer holds the IN deal: rebuild it from the runner's ACK (fill price/time)
            a = ack_by[pid]; o = outs[0]
            try: ta = int(dt.datetime.strptime(a.get("ts_utc", "")[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=UTC).timestamp())
            except Exception: ta = o["t"]
            ins = [dict(ticket=int(a.get("deal") or 0), t=ta, sym=o["sym"], type=1 - o["type"], entry=0, vol=sum(d["vol"] for d in outs),
                        price=float(a.get("price") or 0), profit=0.0, comm=0.0, swap=0.0, fee=0.0, magic=o["magic"], pos=pid, order=int(a.get("order") or 0))]
            ds = ins + ds
        if not ins: continue
        vin = sum(d["vol"] for d in ins); vout = sum(d["vol"] for d in outs)
        side = 1 if ins[0]["type"] == 0 else -1
        entry = sum(d["price"] * d["vol"] for d in ins) / vin
        closed = vout >= vin - 1e-9 and pid not in open_ids
        q = None
        for d in ins:
            q = by_deal.get(d["ticket"]) or by_order.get(d["order"]) or q
        mg = ins[0]["magic"]
        if mg == magic or q is not None:                            # runner magic, or matched to a runner fill (9310 runs magic 0)
            if q is None: strat, src = "RUNNER_UNMATCHED", "runner"
            elif q.get("rc_strategy_id"): strat, src = q["rc_strategy_id"], "research_cycle"
            elif q.get("source") == "research_os": strat, src = "research_os_main", "research_os"
            else: strat, src = "MACROSS_M1", "macross"
        else:
            strat, src = labels.get(mg, "MANUAL_MAGIC0" if mg == 0 else "MAGIC_..%s" % str(mg)[-3:]), "other_magic"
        sl = float(q["stop_loss"]) if q and q.get("stop_loss") else None
        tp = float(q["take_profit"]) if q and q.get("take_profit") else None
        net = sum(d["profit"] + d["comm"] + d["swap"] + d["fee"] for d in ds)
        row = dict(acct=acct, pos=pid, strategy=strat, source=src, magic_label=("RUNNER" if (mg == magic or q is not None) else labels.get(mg, "OTHER")),
                   symbol=ins[0]["sym"], side=side, t=ins[0]["t"], entry_utc=iso(ins[0]["t"]), entry=round(entry, 5), vol=vin,
                   sl=sl, tp=tp, closed=closed, net_usd=round(net, 2), trigger=(q or {}).get("entry_trigger"))
        if closed:
            exitp = sum(d["price"] * d["vol"] for d in outs) / vout
            gross_out = sum(d["profit"] for d in outs)
            mv = (exitp - entry) * side
            vpp = gross_out / (vin * mv) if abs(mv) > 2e-5 * abs(entry) and gross_out else VPP_DEFAULT.get(row["symbol"], 1.0)
            row.update(exit=round(exitp, 5), t_exit=outs[-1]["t"], exit_utc=iso(outs[-1]["t"]), vpp=round(vpp, 4))
            if sl:
                d0 = abs(entry - sl); risk = d0 * vin * vpp
                row["R"] = round(net / risk, 3) if risk > 0 else None
                row["exit_kind"] = "SL" if abs(exitp - sl) <= 0.15 * d0 else ("TP" if tp and abs(exitp - tp) <= 0.15 * d0 else "OTHER")
        trades.append(row)
    return trades

def stats(T):
    T = sorted(T, key=lambda x: x.get("t_exit", 0)); n = len(T)
    R = [x["R"] for x in T if x.get("R") is not None]; U = [x["net_usd"] for x in T]
    pr = sum(r for r in R if r > 0); nr = -sum(r for r in R if r < 0); pu = sum(u for u in U if u > 0); nu = -sum(u for u in U if u < 0)
    eq = pk = dd = 0.0
    for r in R: eq += r; pk = max(pk, eq); dd = max(dd, pk - eq)
    tot = round(sum(R), 2) if R else None
    return dict(trades=n, graded_in_R=len(R), wins=sum(1 for u in U if u > 0), win_rate=round(sum(1 for u in U if u > 0) / n, 3) if n else None,
                total_r=tot, avg_r=round(sum(R) / len(R), 3) if R else None, pf_r=round(pr / nr, 3) if nr > 0 else (None if not R else "inf"),
                max_dd_r=round(dd, 2) if R else None, usd=round(sum(U), 2), pf_usd=round(pu / nu, 3) if nu > 0 else (None if not U else "inf"),
                score=round(tot / max(1.0, dd), 3) if R else None)

# ------------------------------------------------------------------ bars + features
class Bars:
    def __init__(s):
        s.t5, s.b5 = BT.load("XAUUSD")
        s.t1, s.b1 = E.resample(s.t5, s.b5, 3600); s.a1 = E.atr(s.b1, 14)
        s.t4, s.b4 = E.resample(s.t5, s.b5, 14400); s.d4 = np.sign(s.b4[:, 3] - E.ema(s.b4[:, 3], 200)); s.d4[:200] = 0
        s.tD, s.bD = E.resample(s.t5, s.b5, 86400); s.dD = np.sign(s.bD[:, 3] - E.ema(s.bD[:, 3], 200)); s.dD[:200] = 0
        w = 24; hi = s.b1[:, 1]; lo = s.b1[:, 2]
        s.hi24 = np.array([hi[max(0, i - w + 1):i + 1].max() for i in range(len(hi))]); s.lo24 = np.array([lo[max(0, i - w + 1):i + 1].min() for i in range(len(lo))])
    def asof(s, tc, vals, t, fill=np.nan):
        j = np.searchsorted(tc, t, side="right") - 1
        return np.where(j >= 0, vals[np.maximum(j, 0)], fill)

def news_events(state):
    ev = state.setdefault("news", {})
    d = rj(NEWS, {}) or {}
    for e in d.get("events") or []:
        if str(e.get("impact", "")).lower() == "high" and e.get("t"):
            ev["%d|%s|%s" % (int(e["t"]), e.get("ccy"), e.get("title"))] = dict(t=int(e["t"]), ccy=e.get("ccy"), title=e.get("title"))
    return sorted(ev.values(), key=lambda x: x["t"])

def tag_trade(tr, B, news):
    """tags + features for one closed losing trade (XAUUSD bars)."""
    t, s, e = tr["t"], tr["side"], tr["entry"]; tags = []; f = {}
    se = session(t); tags.append("SESSION_" + se); f["hour_utc"] = int((t % 86400) // 3600); f["hour_sast"] = (f["hour_utc"] + 2) % 24
    tags.append("HOUR_%02dUTC" % f["hour_utc"])
    if tr["symbol"] != "XAUUSD" or B is None or t > B.t5[-1] + 300:
        tags.append("NO_BARS_FOR_ANALYSIS"); return tags, f
    h4 = float(B.asof(B.t4 + 14400, B.d4, t, 0)); dD = float(B.asof(B.tD + 86400, B.dD, t, 0))
    f["h4_trend"] = int(h4); f["d1_trend"] = int(dD)
    if h4 * s < 0: tags.append("AGAINST_H4_TREND")
    if dD * s < 0: tags.append("AGAINST_D1_TREND")
    atr = float(B.asof(B.t1 + 3600, B.a1, t)); f["atr_h1"] = round(atr, 3) if np.isfinite(atr) else None
    if tr.get("sl"):
        d0 = abs(e - tr["sl"]); f["stop_dist"] = round(d0, 3)
        if np.isfinite(atr) and atr > 0:
            f["stop_atr_h1"] = round(d0 / atr, 2)
            if d0 < 1.0 * atr: tags.append("TIGHT_STOP_LT_1ATR_H1")
    hi = float(B.asof(B.t1 + 3600, B.hi24, t)); lo = float(B.asof(B.t1 + 3600, B.lo24, t))
    if np.isfinite(hi) and hi > lo:
        rp = (e - lo) / (hi - lo); f["range24_pos"] = round(rp, 2)
        if (s == 1 and rp > 0.9) or (s == -1 and rp < 0.1): tags.append("ENTRY_AT_24H_RANGE_EXTREME")
    if not (7 <= f["hour_utc"] < 20): tags.append("OFF_PEAK_SPREAD_HOURS")
    near = [n for n in news if abs(n["t"] - t) <= 1800 and n.get("ccy") in ("USD", "XAU", "ALL", None)]
    if near: tags.append("HIGH_IMPACT_NEWS_30MIN"); f["news"] = [n["title"] for n in near][:3]
    if tr.get("sl"):
        d0 = abs(e - tr["sl"]); tpd = abs(tr["tp"] - e) if tr.get("tp") else 2 * d0
        i = int(np.searchsorted(B.t5, t, side="right") - 1); end = min(len(B.t5), i + 12 * 24 * 7)
        mfe = 0.0; slj = None; w15 = None
        for j in range(max(i, 0), end):
            hh, ll = B.b5[j, 1], B.b5[j, 2]
            fav = (hh - e) if s == 1 else (e - ll); adv = (e - ll) if s == 1 else (hh - e)
            if w15 is None and adv >= 1.5 * d0: w15 = False
            if w15 is None and fav >= tpd: w15 = True
            if slj is None:
                if adv >= d0: slj = j
                else: mfe = max(mfe, fav / d0)
            if slj is not None and w15 is not None: break
        f["mfe_before_sl_r"] = round(mfe, 2)
        if mfe >= 1.0: tags += ["BREAKEVEN_AT_1R_WOULD_SAVE", "TP_1R_WOULD_WIN"]
        if mfe >= 1.5: tags.append("TP_1_5R_WOULD_WIN")
        if w15: tags.append("WIDER_STOP_1_5X_WOULD_WIN")
        if slj is not None:
            for j in range(slj, min(len(B.t5), slj + 12 * 48)):
                fav = (B.b5[j, 1] - e) if s == 1 else (e - B.b5[j, 2])
                if fav >= tpd: tags.append("STOPPED_THEN_TARGET_HIT_48H"); break
    return tags, f

# ------------------------------------------------------------------ proposals (backtested, never applied)
RULES = {
    "AGAINST_H4_TREND": ("filter", "skip signals against the H4 EMA200 trend"),
    "AGAINST_D1_TREND": ("filter", "skip signals against the D1 EMA200 trend"),
    "TIGHT_STOP_LT_1ATR_H1": ("stop", "stop floor = 1.0 x ATR14(H1) (TP keeps its R multiple)"),
    "ENTRY_AT_24H_RANGE_EXTREME": ("filter", "skip entries in the top 10% (BUY) / bottom 10% (SELL) of the prior 24h range"),
    "OFF_PEAK_SPREAD_HOURS": ("filter", "skip entries 20:00-07:00 UTC (off-peak spread)"),
    "TP_1R_WOULD_WIN": ("tp", "TP 1.0R instead of the strategy TP"),
    "TP_1_5R_WOULD_WIN": ("tp", "TP 1.5R instead of the strategy TP"),
    "WIDER_STOP_1_5X_WOULD_WIN": ("stop", "stop x1.5 with the same TP price distance"),
    "STOPPED_THEN_TARGET_HIT_48H": ("stop", "stop x2.0 with the same TP price distance"),
}
for _n, _a, _b in SESS: RULES["SESSION_" + _n] = ("filter", "skip entries in the %s session (%02d-%02d UTC)" % (_n, _a, _b))

def strategy_def(sid):
    lib = (rj(RC + "/library.json", {}) or {}).get("strategies") or {}
    return lib.get(sid)

def signals_for(st, B):
    import lineup_signals as LS
    fam, p = st["family"], st["params"]
    if fam.startswith("mtf_"):
        tc, side, dist, rr, _ = M.signals(B.t5, B.b5, fam, p); return tc, side, dist, rr
    if fam in ("session_range", "lineup_session"):
        side, dist, rr = E.s_session_range(B.t5, B.b5, p); return B.t5 + 300, side, dist, rr
    if fam == "lineup_williams":
        side, dist = LS.sig_williams(B.t5, B.b5, p["K"], p["S"]); return B.t5 + 300, side, dist, np.full(len(side), float(p["rr"]))
    if fam in E.FAMILIES and E.FAMILIES[fam].get("fn") and p.get("tf") in E.TF:
        sec = E.TF[p["tf"]]; tt, bb = E.resample(B.t5, B.b5, sec); side, dist, rr = E.FAMILIES[fam]["fn"](bb, p); return tt + sec, side, dist, rr
    return None

def apply_rule(tag, tc, side, dist, rr, B):
    side = side.copy(); dist = dist.astype(float).copy(); rr = np.asarray(rr, float).copy()
    hr = (tc % 86400) / 3600.0
    if tag == "AGAINST_H4_TREND": side[B.asof(B.t4 + 14400, B.d4, tc, 0) * side < 0] = 0
    elif tag == "AGAINST_D1_TREND": side[B.asof(B.tD + 86400, B.dD, tc, 0) * side < 0] = 0
    elif tag == "TIGHT_STOP_LT_1ATR_H1":
        a = B.asof(B.t1 + 3600, B.a1, tc); ok = np.isfinite(a); dist[ok] = np.maximum(dist[ok], a[ok])
    elif tag == "ENTRY_AT_24H_RANGE_EXTREME":
        hi = B.asof(B.t1 + 3600, B.hi24, tc); lo = B.asof(B.t1 + 3600, B.lo24, tc)
        c = B.asof(B.t5 + 300, B.b5[:, 3], tc); rp = np.where(hi > lo, (c - lo) / np.where(hi > lo, hi - lo, 1), 0.5)
        side[((side == 1) & (rp > 0.9)) | ((side == -1) & (rp < 0.1))] = 0
    elif tag == "OFF_PEAK_SPREAD_HOURS": side[~((hr >= 7) & (hr < 20))] = 0
    elif tag.startswith("SESSION_"):
        n = tag[8:]; a, b = next((a, b) for nn, a, b in SESS if nn == n); side[(hr >= a) & (hr < b)] = 0
    elif tag == "TP_1R_WOULD_WIN": rr[:] = 1.0
    elif tag == "TP_1_5R_WOULD_WIN": rr[:] = 1.5
    elif tag == "WIDER_STOP_1_5X_WOULD_WIN": dist *= 1.5; rr /= 1.5
    elif tag == "STOPPED_THEN_TARGET_HIT_48H": dist *= 2.0; rr /= 2.0
    else: return None
    return side, dist, rr

def pstats(tr):
    R = [x[3] for x in tr]; p = sum(r for r in R if r > 0); n = -sum(r for r in R if r < 0)
    return dict(trades=len(R), pf=round(p / n, 3) if n > 0 else None, total_r=round(sum(R), 2), avg_r=round(sum(R) / len(R), 3) if R else None)

def test_rule(sid, tag, B, cache):
    st = strategy_def(sid)
    if not st: return dict(status="not_testable", reason="NO_BACKTEST_MODEL_FOR_" + sid.split(":")[0])
    if tag not in RULES: return dict(status="not_testable", reason="NO_RULE_FOR_TAG")
    key = sid
    if key not in cache:
        sg = signals_for(st, B)
        if sg is None: return dict(status="not_testable", reason="FAMILY_NOT_SUPPORTED_" + st["family"])
        tc, side, dist, rr = sg; rr = np.broadcast_to(np.asarray(rr, float), side.shape).copy()
        base = E.simulate("XAUUSD", B.t5, B.b5, tc, side, dist, rr, M.NO_TIME_EXIT_H); cache[key] = (sg, base)
    (tc, side, dist, rr), base = cache[key]
    rr = np.broadcast_to(np.asarray(rr, float), side.shape).copy()
    v = apply_rule(tag, tc, side, dist, rr, B)
    if v is None: return dict(status="not_testable", reason="RULE_NOT_IMPLEMENTED")
    var = E.simulate("XAUUSD", B.t5, B.b5, tc, v[0], v[1], v[2], M.NO_TIME_EXIT_H)
    res = {}
    for lab, f in (("pre2026", lambda x: x[0] < Y0), ("y2026", lambda x: x[0] >= Y0)):
        res[lab] = dict(base=pstats([x for x in base if f(x)]), variant=pstats([x for x in var if f(x)]))
    ok = all((r["variant"]["pf"] or 0) > (r["base"]["pf"] or 0) and r["variant"]["trades"] >= 0.5 * max(1, r["base"]["trades"]) for r in res.values())
    return dict(status="validated" if ok else "rejected", backtest=res,
                reason="PF up in 2022-2025 AND 2026, trades >= 50% in both" if ok else "fails: needs PF up in BOTH periods with >= 50% of trades")

def make_proposals(tag_counts, B, state, label="live"):
    out = []; cache = {}; pc = state.setdefault("proposal_cache", {})
    for sid, tc in sorted(tag_counts.items()):
        for tag, n in sorted(tc.items()):
            if n < MIN_LOSSES or tag.startswith("HOUR_") or tag == "NO_BARS_FOR_ANALYSIS" or tag == "BREAKEVEN_AT_1R_WOULD_SAVE" and False: continue
            ck = "%s|%s|%s|%d" % (label, sid, tag, n)
            if tag == "BREAKEVEN_AT_1R_WOULD_SAVE": r = dict(status="not_testable", reason="BREAKEVEN_SIMULATOR_NOT_BUILT_YET (see TP_1R/TP_1_5R tests)")
            elif ck in pc: r = pc[ck]
            else:
                try: r = test_rule(sid, tag, B, cache)
                except Exception as exc:  # noqa: BLE001
                    r = dict(status="error", reason=type(exc).__name__ + ":" + str(exc)[:120])
                pc[ck] = dict(r, tested_at=iso(time.time()))
            kind, desc = RULES.get(tag, ("?", "?"))
            out.append(dict(id="%s|%s" % (sid, tag), strategy=sid, tag=tag, losses_with_tag=n, rule_kind=kind, rule=desc,
                            applied=False, note="proposal only - NOT applied to the live 9839 lineup", **{k: v for k, v in r.items()}))
    return out

# ------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--selftest", action="store_true", help="exercise loss tagging + proposals on 2026 BACKTEST losses of the 9839 lineup (writes selftest-*.json only)")
    args = ap.parse_args()
    t0 = time.time(); os.makedirs(OUT, exist_ok=True)
    state = rj(OUT + "/state.json", {}) or {}
    errors = []; trades = {}
    for a in ACCTS:
        try: trades[a] = grade_account(a, state)
        except Exception as exc:  # noqa: BLE001  (retired/missing accounts are skipped, never fatal)
            errors.append("%s GRADE %s: %s" % (a, type(exc).__name__, str(exc)[:160])); trades[a] = []
    fwd = {}
    for a, T in trades.items():
        closed = [x for x in T if x["closed"]]
        by = collections.defaultdict(list)
        for x in closed: by[x["strategy"]].append(x)
        tab = {s: dict(stats(v), source=v[0]["source"]) for s, v in by.items()}
        ranked = sorted([s for s in tab if tab[s]["score"] is not None], key=lambda s: -tab[s]["score"])
        for i, s in enumerate(ranked): tab[s]["forward_rank"] = i + 1
        fwd[a] = dict(closed=len(closed), open=sum(1 for x in T if not x["closed"]), graded_in_R=sum(1 for x in closed if x.get("R") is not None),
                      strategies=tab, open_by_strategy=dict(collections.Counter(x["strategy"] for x in T if not x["closed"])))
    B = None
    try: B = Bars()
    except Exception as exc:  # noqa: BLE001
        errors.append("BARS %s: %s" % (type(exc).__name__, str(exc)[:160]))
    news = news_events(state)
    losses = []; tagc = collections.defaultdict(collections.Counter)
    for x in [x for x in trades.get("9839", []) if x["closed"] and x["net_usd"] < 0]:
        try: tags, feat = tag_trade(x, B, news)
        except Exception as exc:  # noqa: BLE001
            tags, feat = ["TAG_ERROR"], {"error": str(exc)[:120]}
        losses.append(dict({k: x.get(k) for k in ("strategy", "source", "magic_label", "pos", "symbol", "entry_utc", "exit_utc", "entry", "sl", "tp", "exit", "net_usd", "R", "exit_kind", "trigger")},
                           side="BUY" if x["side"] == 1 else "SELL", tags=tags, features=feat))
        for tg in tags: tagc[x["strategy"]][tg] += 1
    props = make_proposals({k: dict(v) for k, v in tagc.items()}, B, state) if B is not None else []
    now = iso(time.time())
    la = dict(schema="abutron.ros_learner.loss_analysis.v1", generated_at=now, account="IC 9839 (DEMO)", closed_losses=len(losses),
              tag_counts_by_strategy={k: dict(v.most_common()) for k, v in tagc.items()}, losses=losses,
              per_strategy_summary=fwd.get("9839", {}).get("strategies", {}),
              notes=["R = net USD / (|entry-SL| x volume x USD-per-point) for runner trades (SL from the runner request); other magics are USD-graded",
                     "counterfactuals use the Research OS/HistData M5 archive (bid bars); tags are evidence, not proof"])
    wj(OUT + "/loss-analysis.json", la)
    wj(OUT + "/forward.json", dict(schema="abutron.ros_learner.forward.v1", generated_at=now, accounts=fwd,
                                     score_rule="score = total R / max(1, max drawdown in R); forward_rank by score (R-graded strategies only)"))
    wj(OUT + "/proposals.json", dict(schema="abutron.ros_learner.proposals.v1", generated_at=now, min_losses_per_tag=MIN_LOSSES,
                                       validation="PF must improve on 2022-2025 AND on 2026 (held out), with >= 50% of trades in both; never auto-applied",
                                       proposals=props))
    wj(OUT + "/trades.json", dict(generated_at=now, trades=trades))
    if args.selftest and B is not None:
        st_out = {}; tc2 = collections.defaultdict(collections.Counter); cache = {}
        ids = [x for x in (os.environ.get("ROS_LEARNER_SELFTEST_IDS") or "").split(",") if x] or \
              [x for x in re.findall(r"ABUTRON_RC_ALLOW_IDS=(\S+)", open("/etc/abutron/rc-lineup-9839.env").read())[0].split(",")]
        for sid in ids:
            st = strategy_def(sid); sg = signals_for(st, B) if st else None
            if sg is None: continue
            tc, side, dist, rr = sg; rr = np.broadcast_to(np.asarray(rr, float), side.shape).copy()
            base = E.simulate("XAUUSD", B.t5, B.b5, tc, side, dist, rr, M.NO_TIME_EXIT_H); cache[sid] = ((tc, side, dist, rr), base)
            nz = np.flatnonzero(side != 0); ent = np.searchsorted(B.t5, tc[nz], side="left"); m = {}
            for k, i in enumerate(nz):
                if ent[k] < len(B.t5): m.setdefault(int(B.t5[ent[k]]), (int(side[i]), float(dist[i]), float(rr[i])))
            n_l = 0
            for tr in base:
                if tr[0] < Y0 or tr[3] >= 0 or tr[0] not in m: continue
                s, d, R = m[tr[0]]; e = float(B.b5[np.searchsorted(B.t5, tr[0]), 0])
                x = dict(symbol="XAUUSD", t=tr[0], side=s, entry=e, sl=e - s * d, tp=e + s * R * d)
                tags, _ = tag_trade(x, B, news); n_l += 1
                for tg in tags: tc2[sid][tg] += 1
            st_out[sid] = dict(losses_2026=n_l, tags=dict(tc2[sid].most_common()))
        sp = {}
        for sid in tc2:
            for tag, n in tc2[sid].items():
                if n < MIN_LOSSES or tag.startswith("HOUR_") or tag not in RULES: continue
                try: r = test_rule(sid, tag, B, cache)
                except Exception as exc:  # noqa: BLE001
                    r = dict(status="error", reason=str(exc)[:120])
                sp["%s|%s" % (sid, tag)] = dict(losses_with_tag=n, rule=RULES[tag][1], **r)
        wj(OUT + "/selftest-proposals.json", dict(generated_at=now, note="SELFTEST on 2026 BACKTEST losses (not live trades); nothing applied", tags=st_out, proposals=sp))
    state["last_run"] = dict(at=now, runtime_s=round(time.time() - t0, 1), errors=errors)
    wj(OUT + "/state.json", state)
    wj(OUT + "/last-run.json", state["last_run"])
    print(json.dumps(dict(ok=not errors, runtime_s=round(time.time() - t0, 1), graded={a: fwd[a]["closed"] for a in fwd},
                          open={a: fwd[a]["open"] for a in fwd}, losses_9839=len(losses), proposals=len(props), errors=errors)))
    return 0

def main_with_ledger():
    rc = main()
    if "--selftest" not in sys.argv:
        try:
            import ros_ledger                     # unified all-account ledger (David t606u, 11 Dec 2026); read-only on every account
            ros_ledger.main()
        except Exception as exc:  # noqa: BLE001
            print(json.dumps({"ledger_error": "%s: %s" % (type(exc).__name__, str(exc)[:160])}))
    return rc

if __name__ == "__main__":
    sys.exit(main_with_ledger())
