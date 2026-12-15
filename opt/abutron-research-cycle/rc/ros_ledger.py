#!/usr/bin/env python3
"""Abutron unified cross-account trade ledger + scorecard + loss analysis (David t606u / t608u, 11 Dec 2026).
READ-ONLY on every account: reads EA/ledger/copier files and SQLite (immutable=1), writes only to the learner dir.
Outputs (OUT=/var/lib/abutron-research-os/learner): ledger.json (persistent, accumulating), ledger-scorecard.json,
ledger-loss-analysis.json, tg-history-replay.json (cached), ledger-recommendations.json.
"""
from __future__ import annotations
import sys, os, re, json, time, glob, sqlite3, collections, datetime as dt
sys.path.insert(0, "/opt/abutron-research-cycle/vendor"); sys.path.insert(0, "/opt/abutron-research-cycle/rc")
import numpy as np
import ros_learner as RL

OUT = RL.OUT; UTC = dt.timezone.utc; TG = "/var/lib/abutron-tg"
FP = ("0512", "1622", "1636", "2582")
BROKER = {"9839": "IC Markets demo", "9310": "IC Markets demo", "ULTIMA": "Ultima Markets LIVE (read-only)"}
for _a in FP: BROKER[_a] = "FP Markets demo (retired V9)"
FILTERS = ["SESSION_ASIA", "SESSION_LONDON", "SESSION_NY", "SESSION_LATE_NY", "SESSION_ROLLOVER", "AGAINST_H4_TREND", "AGAINST_D1_TREND",
           "TIGHT_STOP_LT_1ATR_H1", "ENTRY_AT_24H_RANGE_EXTREME", "OFF_PEAK_SPREAD_HOURS", "HIGH_IMPACT_NEWS_30MIN"]
XAU_COST = 0.30          # price units round trip (spread+commission proxy) for bar replays
SPLIT_TG = int(dt.datetime(2026, 10, 1, tzinfo=UTC).timestamp())

def ro(p): return sqlite3.connect("file:%s?mode=ro&immutable=1" % p, uri=True)
def pts(s):
    if s in (None, ""): return None
    try: return int(dt.datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp())
    except ValueError: return None
def fnum(x):
    try:
        v = float(x); return v if v else None
    except (TypeError, ValueError): return None
def nsym(s):
    s = re.sub(r"\.[A-Za-z]+$", "", str(s or "").upper()); return {"GOLD": "XAUUSD", "DE40": "GER40"}.get(s, s)
def vpp_default(sym, price=1.0):
    if sym == "XAUUSD": return 100.0
    if sym == "XAGUSD": return 5000.0
    if re.fullmatch(r"[A-Z]{6}", sym) and sym not in ("BTCUSD", "ETHUSD", "XTIUSD", "XBRUSD"):
        return 100000.0 if sym.endswith("USD") else 100000.0 / max(price, 1e-9)
    return 1.0
def own_vpp(sym, entry, exitp, side, vol, gross):
    mv = (exitp - entry) * side
    if gross and vol and abs(mv) > 2e-5 * abs(entry):
        v = gross / (vol * mv)
        if v > 0: return v
    return vpp_default(sym, entry)
def r_of(net, entry, sl, vol, vpp):
    if not sl or not vol or not vpp: return None
    d = abs(entry - sl)
    return round(net / (d * vol * vpp), 3) if d > 0 else None

# ------------------------------------------------------------------ attribution maps
def tg_map():
    M = {}; req = {}
    for fn in ("orders.jsonl", "smc.jsonl"):
        for d in RL.jl(TG + "/" + fn):
            k = d.get("kind") or ""
            if k in ("REQUEST", "SMC_REQUEST"): req[d.get("request_id")] = d; continue
            if k not in ("ACK", "SMC_ACK"): continue
            q = req.get(d.get("request_id")) or {}
            sig = str(d.get("signal") or q.get("signal") or "")
            src = "SMC_BOT" if fn == "smc.jsonl" else "TG:" + (sig.split(":")[0] or "unknown")
            info = dict(source=src, signal=sig, sl=fnum(d.get("sl")) or fnum(q.get("sl")), tp=fnum(d.get("tp")) or fnum(q.get("tp")), leg=d.get("tag") or q.get("tag"))
            for key in ("ticket", "order", "deal"):
                v = str(d.get(key) or "").strip()
                if v and v != "0": M.setdefault((str(d.get("acct") or q.get("acct")), v), info)
    for d in RL.jl(TG + "/pnl.jsonl"):
        v = str(d.get("ticket") or "")
        if v: M.setdefault((str(d.get("acct")), v), dict(source="TG:" + str(d.get("source")), signal=d.get("signal"), sl=None, tp=None))
    return M

def fp_engine_map(a):
    M = {}; ros = set(); h4 = set(); base = "/var/lib/abutron-v9-production-fp-%s" % a
    for d in RL.jl(base + "/research-os-decisions.jsonl"):
        if d.get("decision") == "SENT" and d.get("candidate_id"): ros.add(d["candidate_id"])
    for d in RL.jl(base + "/trend-h4-decisions.jsonl"):
        if d.get("candidate_id") and str(d.get("decision", "")).startswith("SIGNAL"): h4.add(d["candidate_id"])
    try:
        c = ro(base + "/engine.db")
        for cid, pt, nt, bd, sl, tp in c.execute("select candidate_id,native_position_ticket,native_ticket,broker_deal_id,stop_loss,take_profit from order_receipts"):
            src = "ROS:fp_main_scan" if cid in ros else ("TREND_H4" if cid in h4 else "V9_APEX_ENGINE")
            for x in (pt, nt, bd):
                if x not in (None, "", 0, "0"): M.setdefault(str(x), dict(source=src, sl=fnum(sl), tp=fnum(tp)))
    except sqlite3.Error: pass
    return M

# ------------------------------------------------------------------ ledger rows
def ic_rows(tgm):
    d = RL.rj(OUT + "/trades.json", {}) or {}
    T = d.get("trades") or []
    if isinstance(T, dict): T = [x for v in T.values() for x in v]
    rows = []
    m = {"TG_VIP_COPIER": "TG:unknown_channel", "CN_CALLISTO_BOT": "CN_CALLISTO_BOT", "research_os_main": "ROS:main_scan",
         "MACROSS_M1": "MACROSS_M1", "MANUAL_MAGIC0": "MANUAL", "RUNNER_UNMATCHED": "RUNNER_UNMATCHED"}
    for x in T:
        if not x.get("closed"): continue
        a = str(x["acct"]); g = tgm.get((a, str(x["pos"])))
        if g and x.get("magic_label") != "RUNNER": src = g["source"]
        elif x["strategy"] in m: src = m[x["strategy"]]
        elif ":" in x["strategy"]: src = "ROS:" + x["strategy"].split(":")[0]
        else: src = x["strategy"]
        sl = x.get("sl") or (g or {}).get("sl"); tp = x.get("tp") or (g or {}).get("tp")
        sym = nsym(x["symbol"]); vpp = x.get("vpp") or vpp_default(sym, x["entry"])
        R = x.get("R") if x.get("R") is not None else r_of(x["net_usd"], x["entry"], sl, x["vol"], vpp)
        rows.append(dict(key="%s|%s" % (a, x["pos"]), acct=a, broker=BROKER.get(a, "?"), source=src, symbol=sym, side=x["side"], t=x["t"],
                         entry_utc=x["entry_utc"], entry=x["entry"], t_exit=x.get("t_exit"), exit_utc=x.get("exit_utc"), exit=x.get("exit"),
                         sl=sl, tp=tp, vol=x["vol"], vpp=vpp, net_usd=x["net_usd"], R=R, estimated=False, origin="EA_DEALS+runner/copier logs"))
    return rows

def fp_rows(a, tgm):
    p = "/var/lib/abutron-v9-production-fp-%s/ledger.sqlite" % a
    if not os.path.exists(p): return []
    em = fp_engine_map(a); P = collections.OrderedDict()
    for r in ro(p).execute("select position_id,symbol,position_side,close_reason,volume,close_price,close_time_utc,net_attrib,entry_time_utc,entry_price,profit from closed_deals order by close_time_utc"):
        P.setdefault(str(r[0]), []).append(r)
    rows = []
    for pid, ds in P.items():
        vol = sum(d[4] or 0 for d in ds)
        if vol <= 0: continue
        sym = nsym(ds[0][1]); side = 1 if str(ds[0][2]).upper().startswith("B") else -1
        entry = float(ds[0][9] or 0); exitp = sum((d[5] or 0) * (d[4] or 0) for d in ds) / vol
        net = round(sum(d[7] or 0 for d in ds), 2); gross = sum(d[10] or 0 for d in ds)
        g = tgm.get((a, pid)); e = em.get(pid)
        if g: src, sl, tp = g["source"], g.get("sl"), g.get("tp")
        elif e: src, sl, tp = e["source"], e.get("sl"), e.get("tp")
        else: src, sl, tp = "FP_UNATTRIBUTED_V9_OR_MANUAL", None, None
        vpp = own_vpp(sym, entry, exitp, side, vol, gross)
        t = pts(ds[0][8]); te = pts(ds[-1][6])
        rows.append(dict(key="%s|%s" % (a, pid), acct=a, broker=BROKER[a], source=src, symbol=sym, side=side, t=t, entry_utc=RL.iso(t) if t else None,
                         entry=entry, t_exit=te, exit_utc=RL.iso(te) if te else None, exit=round(exitp, 5), sl=sl, tp=tp, vol=vol, vpp=round(vpp, 4),
                         net_usd=net, R=r_of(net, entry, sl, vol, vpp), estimated=False, close_reasons=sorted({str(d[3]) for d in ds}),
                         origin="FP ledger.sqlite closed_deals"))
    return rows

def ultima_rows():
    rows = []
    for d in RL.jl(TG + "/pnl.jsonl"):
        if str(d.get("acct")) != "ULTIMA": continue
        te = pts(d.get("ts_utc"))
        rows.append(dict(key="ULTIMA|%s" % d.get("ticket"), acct="ULTIMA", broker=BROKER["ULTIMA"], source="TG:" + str(d.get("source")), symbol="XAUUSD",
                         side=None, t=None, entry_utc=None, entry=None, t_exit=te, exit_utc=d.get("ts_utc"), exit=None, sl=None, tp=None, vol=None,
                         net_usd=float(d.get("pl_est") or 0), R=None, estimated=True, origin="tg pnl.jsonl (last floating P/L, estimate)"))
    return rows

# ------------------------------------------------------------------ bar replay helpers
def j_at(B, t):  return int(np.searchsorted(B.t5, t, side="right") - 1)
def excursion(B, r):
    """MAE/MFE between entry and exit on M5 bid bars (XAUUSD)."""
    if r.get("symbol") != "XAUUSD" or not r.get("t") or not r.get("t_exit") or r["t"] > B.t5[-1] + 300 or r["t"] < B.t5[0]: return None
    i = j_at(B, r["t"]); j = j_at(B, r["t_exit"])
    if i < 0 or j < i: return None
    seg = B.b5[i:j + 1]; s = r["side"]; e = r["entry"]
    adv = (e - seg[:, 2]) if s == 1 else (seg[:, 1] - e); fav = (seg[:, 1] - e) if s == 1 else (e - seg[:, 2])
    mae = max(0.0, float(adv.max())); mfe = max(0.0, float(fav.max())); k = int(adv.argmax())
    u = (r.get("vol") or 0) * 100.0
    o = dict(mae_pts=round(mae, 2), mfe_pts=round(mfe, 2), mae_usd=round(mae * u, 2), mfe_usd=round(mfe * u, 2), t_to_mae_min=int((B.t5[i + k] - r["t"]) / 60))
    if r.get("sl"):
        d = abs(e - r["sl"])
        if d > 0: o.update(mae_r=round(mae / d, 2), mfe_r=round(mfe / d, 2))
    return o

def sim(B, j0, s, e, L, T, maxbars, cost=XAU_COST):
    """walk M5 bars from j0 (inclusive): first SL/TP touch (same bar -> SL). -> R_net, mae_r, k_exit"""
    d = abs(e - L)
    if d <= 0 or j0 >= len(B.t5): return None
    j1 = min(len(B.t5), j0 + maxbars); H = B.b5[j0:j1, 1]; Lo = B.b5[j0:j1, 2]
    if not len(H): return None
    hs = (Lo <= L) if s == 1 else (H >= L); ht = (H >= T) if s == 1 else (Lo <= T)
    iS = int(np.argmax(hs)) if hs.any() else 10 ** 9; iT = int(np.argmax(ht)) if ht.any() else 10 ** 9
    if iS == iT == 10 ** 9: k = len(H) - 1; x = float(B.b5[j0 + k, 3])
    elif iS <= iT: k = iS; x = L
    else: k = iT; x = T
    adv = (e - Lo[:k + 1]) if s == 1 else (H[:k + 1] - e)
    mae = min(1.0, max(0.0, float(adv.max())) / d) if k != iS else 1.0
    return ((x - e) * s - cost) / d, mae, k

def rstats(Rs, maes=None):
    n = len(Rs)
    if not n: return dict(trades=0)
    p = sum(r for r in Rs if r > 0); q = -sum(r for r in Rs if r < 0); eq = pk = dd = 0.0
    for r in Rs: eq += r; pk = max(pk, eq); dd = max(dd, pk - eq)
    o = dict(trades=n, win_pct=round(100.0 * sum(1 for r in Rs if r > 0) / n, 1), pf=round(p / q, 3) if q > 0 else None, total_r=round(sum(Rs), 2), max_dd_r=round(dd, 2))
    if maes: o.update(avg_mae_r=round(float(np.mean(maes)), 3), pct_mae_lt_0_3r=round(100.0 * sum(1 for m in maes if m < 0.3) / len(maes), 1))
    return o

# ------------------------------------------------------------------ TG history replay (6 months of channel posts)
def tg_history_replay(B, state):
    files = sorted(glob.glob(TG + "/history/*.jsonl")); sig = "|".join("%s:%d:%d" % (f, os.path.getsize(f), int(os.path.getmtime(f))) for f in files) + "|v3|%d" % int(B.t5[-1] // 86400)
    cache = RL.rj(OUT + "/tg-history-replay.json", {}) or {}
    if cache.get("sig") == sig: return cache
    sys.path.insert(0, "/opt/abutron-tg")
    import tgparse as P
    parsers = {"fxtv_vip3": P.parse_signal, "fxtradingvision": P.parse_signal, "pat": P.parse_pat_signal}
    res = {"sig": sig, "generated_at": RL.iso(time.time()), "in_sample_flag": "IN-SAMPLE: channel's own posts replayed on M5 bid bars; periods Jun-Sep 2026 (A) vs Oct-Dec 2026 (B)",
           "method": "entry: market at next M5 open if within 0.3x SL distance of the posted entry, else limit at the posted entry for 1h; SL as posted; TP1; max 48h; cost 0.30",
           "channels": {}}
    for f in files:
        ch = os.path.basename(f)[:-6]; fn = parsers.get(ch)
        if not fn: continue
        T = []; parsed = 0; seen = set()
        for l in open(f, encoding="utf-8", errors="replace"):
            try: m = json.loads(l)
            except ValueError: continue
            try: s0 = fn(m.get("text") or "")
            except Exception: s0 = None  # noqa: BLE001
            if not s0 or s0.get("error") or s0.get("symbol") != "XAUUSD" or not s0.get("tps"): continue
            parsed += 1; t = pts(m.get("date"))
            if not t or t < B.t5[0] or t > B.t5[-1] - 3600: continue
            s = 1 if s0["side"] == "BUY" else -1; e = float(s0["entry"]); L = float(s0["sl"]); T1 = float(s0["tps"][0]); d = abs(e - L)
            key = (s, round(e, 1), round(L, 1))
            if key in seen or d <= 0: continue
            seen.add(key)
            j = j_at(B, t) + 1
            if j >= len(B.t5): continue
            o = float(B.b5[j, 0])
            if abs(o - e) > 0.03 * e: continue                    # different price feed / stale post
            if abs(o - e) <= 0.3 * d or s0.get("now"): fill, ej = o, j
            else:
                fill = None
                for k in range(j, min(len(B.t5), j + 12)):
                    if (s == 1 and B.b5[k, 2] <= e) or (s == -1 and B.b5[k, 1] >= e): fill, ej = e, k; break
                if fill is None: continue
            if (fill - L) * s <= 0: continue
            r = sim(B, ej, s, fill, L, T1, 12 * 48)
            if r is None: continue
            tr = dict(t=int(B.t5[ej]), side=s, entry=fill, sl=L, tp=T1, symbol="XAUUSD")
            tags, feat = RL.tag_trade(dict(tr, sl=None), B, [])
            atr = feat.get("atr_h1")
            if atr and abs(fill - L) < atr: tags.append("TIGHT_STOP_LT_1ATR_H1")
            better = {}
            for X in (0.1, 0.2, 0.3):
                lim = fill - s * X * abs(fill - L); bf = None
                for k in range(ej, min(len(B.t5), ej + 12)):
                    if (s == 1 and B.b5[k, 2] <= lim) or (s == -1 and B.b5[k, 1] >= lim): bf = k; break
                if bf is not None:
                    rb = sim(B, bf, s, lim, L, T1, 12 * 48); better[str(X)] = [round(rb[0], 3), round(rb[1], 3)] if rb else None
                else: better[str(X)] = None
            T.append(dict(t=tr["t"], side=s, R=round(r[0], 3), mae=round(r[1], 3), tags=tags, better=better))
        res["channels"][ch] = dict(posts=parsed, replayed=len(T), trades=T)
    RL.wj(OUT + "/tg-history-replay.json", res)
    return res

def tg_history_summary(rep):
    out = {}
    for ch, d in rep.get("channels", {}).items():
        T = d["trades"]
        if not T: continue
        A = [x for x in T if x["t"] < SPLIT_TG]; Bp = [x for x in T if x["t"] >= SPLIT_TG]
        base = dict(all=rstats([x["R"] for x in T], [x["mae"] for x in T]), A=rstats([x["R"] for x in A]), B=rstats([x["R"] for x in Bp]))
        filt = {}
        for f in FILTERS:
            if f == "HIGH_IMPACT_NEWS_30MIN": continue
            ka = [x["R"] for x in A if f not in x["tags"]]; kb = [x["R"] for x in Bp if f not in x["tags"]]
            sa, sb = rstats(ka), rstats(kb)
            ok = all([sa.get("pf") and base["A"].get("pf") and sa["pf"] > base["A"]["pf"], sb.get("pf") and base["B"].get("pf") and sb["pf"] > base["B"]["pf"],
                      len(ka) >= 0.5 * len(A), len(kb) >= 0.5 * len(Bp)])
            filt["skip_" + f] = dict(A=sa, B=sb, all=rstats(ka + kb), validated_two_period=bool(ok))
        bet = {}
        for X in ("0.1", "0.2", "0.3"):
            rs = [x["better"].get(X) for x in T]; got = [b for b in rs if b]
            ra = [x["better"][X][0] for x in A if x["better"].get(X)]; rb = [x["better"][X][0] for x in Bp if x["better"].get(X)]
            sa, sb = rstats(ra), rstats(rb)
            ok = all([sa.get("pf") and base["A"].get("pf") and sa["pf"] > base["A"]["pf"], sb.get("pf") and base["B"].get("pf") and sb["pf"] > base["B"]["pf"],
                      len(ra) >= 0.5 * len(A), len(rb) >= 0.5 * len(Bp)])
            bet["limit_better_by_%sx_SL" % X] = dict(fill_rate=round(100.0 * len(got) / len(T), 1), all=rstats([b[0] for b in got], [b[1] for b in got]), A=sa, B=sb, validated_two_period=bool(ok))
        out[ch] = dict(posts_parsed=d["posts"], replayed=d["replayed"], baseline=base, filters=filt, better_price=bet,
                       mae_winners=_q([x["mae"] for x in T if x["R"] > 0]), mae_losers=_q([x["mae"] for x in T if x["R"] <= 0]))
    return out

def _q(v):
    if not v: return None
    a = np.asarray(v, float); return dict(n=len(a), median=round(float(np.median(a)), 3), p75=round(float(np.percentile(a, 75)), 3), p90=round(float(np.percentile(a, 90)), 3))

# ------------------------------------------------------------------ scorecard
def card(rows):
    rows = sorted(rows, key=lambda r: r.get("t_exit") or 0); U = [r["net_usd"] for r in rows]; n = len(rows)
    p = sum(u for u in U if u > 0); q = -sum(u for u in U if u < 0); eq = pk = dd = 0.0
    for u in U: eq += u; pk = max(pk, eq); dd = max(dd, pk - eq)
    R = [r["R"] for r in rows if r.get("R") is not None]
    o = dict(trades=n, wins=sum(1 for u in U if u > 0), win_pct=round(100.0 * sum(1 for u in U if u > 0) / n, 1) if n else None,
             pf_usd=round(p / q, 3) if q > 0 else None, net_usd=round(sum(U), 2), max_dd_usd=round(dd, 2), graded_r=len(R),
             total_r=round(sum(R), 2) if R else None, pf_r=round(sum(r for r in R if r > 0) / -sum(r for r in R if r < 0), 3) if R and any(r < 0 for r in R) else None,
             estimated=sum(1 for r in rows if r.get("estimated")), accounts=sorted({r["acct"] for r in rows}),
             first=min((r.get("entry_utc") or r.get("exit_utc") or "~") for r in rows), last=max((r.get("exit_utc") or "") for r in rows))
    M = [r["exc"]["mae_r"] for r in rows if r.get("exc") and r["exc"].get("mae_r") is not None]
    if M: o.update(avg_mae_r=round(float(np.mean(M)), 3), pct_mae_lt_0_3r=round(100.0 * sum(1 for m in M if m < 0.3) / len(M), 1))
    return o

def verdict(c):
    if c["trades"] < 10: return "INSUFFICIENT_DATA"
    if (c["pf_usd"] or 0) < 0.8 and c["net_usd"] < 0: return "OFF"
    if (c["pf_usd"] or 0) >= 1.1 and c["net_usd"] > 0: return "ON"
    return "REVIEW"

def main():
    t0 = time.time(); errors = []
    state = RL.rj(OUT + "/ledger-state.json", {}) or {}
    led = RL.rj(OUT + "/ledger.json", {}) or {}; rows = led.get("rows") or {}
    tgm = {}
    try: tgm = tg_map()
    except Exception as exc: errors.append("TGMAP %s" % type(exc).__name__)  # noqa: BLE001
    new = []
    for name, fn in [("IC", lambda: ic_rows(tgm))] + [("FP" + a, (lambda a=a: fp_rows(a, tgm))) for a in FP] + [("ULTIMA", ultima_rows)]:
        try: new += fn()
        except Exception as exc: errors.append("%s %s: %s" % (name, type(exc).__name__, str(exc)[:120]))  # noqa: BLE001
    for r in new:
        old = rows.get(r["key"]) or {}
        for k in ("tags", "features", "exc", "tag_t"):
            if k in old and old.get("t_exit") == r.get("t_exit"): r[k] = old[k]
        rows[r["key"]] = r
    B = None
    try: B = RL.Bars()
    except Exception as exc: errors.append("BARS %s" % type(exc).__name__)  # noqa: BLE001
    news = RL.news_events(state)
    cov = collections.Counter()
    for r in rows.values():
        if r.get("estimated") or r.get("t") is None: cov["no_entry_data"] += 1; continue
        if r["symbol"] != "XAUUSD": cov["non_xau_no_bars"] += 1
        if B is None: continue
        fresh = r.get("tag_t") and (r.get("t_exit") or 0) < r["tag_t"] - 3 * 86400
        if not fresh:
            try:
                tags, feat = RL.tag_trade(dict(r), B, news); r["tags"], r["features"] = tags, feat
                r["exc"] = excursion(B, r); r["tag_t"] = int(time.time())
            except Exception as exc: r["tags"] = ["TAG_ERROR"]; errors.append("TAG %s" % type(exc).__name__)  # noqa: BLE001
        if r["symbol"] == "XAUUSD": cov["xau_with_bars" if r.get("exc") else "xau_no_bars"] += 1
    led = dict(schema="abutron.ledger.v1", generated_at=RL.iso(time.time()), rows=rows); RL.wj(OUT + "/ledger.json", led)
    R = [r for r in rows.values()]
    by_src = collections.defaultdict(list); by_sa = collections.defaultdict(list); by_acct = collections.defaultdict(list)
    for r in R: by_src[r["source"]].append(r); by_sa[(r["source"], r["acct"])].append(r); by_acct[r["acct"]].append(r)
    rep = {}
    if B is not None:
        try: rep = tg_history_summary(tg_history_replay(B, state))
        except Exception as exc: errors.append("TGHIST %s: %s" % (type(exc).__name__, str(exc)[:120]))  # noqa: BLE001
    lib = (RL.rj(RL.RC + "/library.json", {}) or {}).get("strategies") or {}
    sc = {}
    for s, v in by_src.items():
        c = card(v); c["verdict"] = verdict(c)
        if s.startswith("TG:") and s[3:] in rep: c["history_replay_pf_r"] = rep[s[3:]]["baseline"]["all"].get("pf"); c["history_replay_trades"] = rep[s[3:]]["baseline"]["all"].get("trades")
        if s.startswith("ROS:"):
            bt = next((x for k, x in lib.items() if k.startswith(s[4:] + ":")), None)
            if bt: c["backtest_holdout"] = bt.get("holdout")
        sc[s] = c
    ranked = sorted(sc, key=lambda s: -(sc[s]["net_usd"]))
    for i, s in enumerate(ranked): sc[s]["rank_by_net_usd"] = i + 1
    # loss patterns + in-sample filter replay on the real ledger
    lp = {}
    for s, v in by_src.items():
        tagged = [r for r in v if r.get("tags") and "NO_BARS_FOR_ANALYSIS" not in r["tags"]]
        L = [r for r in tagged if r["net_usd"] < 0]
        if len(tagged) < 5: continue
        cnt = collections.Counter(t for r in L for t in r["tags"] if not t.startswith("HOUR_"))
        base = card(tagged); fl = {}
        for f in FILTERS:
            keep = [r for r in tagged if f not in r["tags"]]
            if len(keep) == len(tagged) or not keep: continue
            c = card(keep)
            fl["skip_" + f] = dict(trades=c["trades"], win_pct=c["win_pct"], pf_usd=c["pf_usd"], net_usd=c["net_usd"], removed=len(tagged) - len(keep),
                                   improves=bool((c["pf_usd"] or 0) > (base["pf_usd"] or 0) and c["net_usd"] > base["net_usd"] and len(keep) >= 0.5 * len(tagged)))
        ex = {k: sum(1 for r in L if k in r["tags"]) for k in ("BREAKEVEN_AT_1R_WOULD_SAVE", "TP_1R_WOULD_WIN", "TP_1_5R_WOULD_WIN", "WIDER_STOP_1_5X_WOULD_WIN", "STOPPED_THEN_TARGET_HIT_48H")}
        M = lambda W: [r["exc"]["mae_r"] for r in W if r.get("exc") and r["exc"].get("mae_r") is not None]
        Mu = lambda W: [r["exc"]["mae_usd"] for r in W if r.get("exc")]
        lp[s] = dict(tagged_trades=len(tagged), losses=len(L), baseline_tagged=dict(trades=base["trades"], win_pct=base["win_pct"], pf_usd=base["pf_usd"], net_usd=base["net_usd"]),
                     top_loss_tags=dict(cnt.most_common(8)), exit_counterfactuals_on_losses=ex, filters_in_sample=fl,
                     mae_r_winners=_q(M([r for r in tagged if r["net_usd"] > 0])), mae_r_losers=_q(M(L)),
                     mae_usd_winners=_q(Mu([r for r in tagged if r["net_usd"] > 0])), mae_usd_losers=_q(Mu(L)),
                     t_to_mae_min_losers=_q([r["exc"]["t_to_mae_min"] for r in L if r.get("exc")]))
    # TG actual-trade better-price replay (in-sample, real ledger)
    bp = {}
    if B is not None:
        for s, v in by_src.items():
            if not (s.startswith("TG:") or s == "SMC_BOT"): continue
            base, var = [], collections.defaultdict(list)
            for r in v:
                if r["symbol"] != "XAUUSD" or not r.get("sl") or not r.get("t") or r["t"] > B.t5[-1]: continue
                s1 = r["side"]; e = r["entry"]; L0 = r["sl"]; T1 = r.get("tp") or e + s1 * abs(e - L0); j = j_at(B, r["t"])
                if (e - L0) * s1 <= 0 or j < 0: continue
                b0 = sim(B, j + 1, s1, e, L0, T1, 12 * 48)
                if not b0: continue
                base.append(b0)
                for X in (0.1, 0.2, 0.3):
                    lim = e - s1 * X * abs(e - L0); f = None
                    for k in range(j + 1, min(len(B.t5), j + 13)):
                        if (s1 == 1 and B.b5[k, 2] <= lim) or (s1 == -1 and B.b5[k, 1] >= lim): f = k; break
                    if f is not None:
                        rb = sim(B, f, s1, lim, L0, T1, 12 * 48)
                        if rb: var[X].append(rb)
            if len(base) >= 5:
                bp[s] = dict(flag="IN-SAMPLE (real ledger trades replayed on M5 bid bars, SL/TP from the copier)", baseline=rstats([x[0] for x in base], [x[1] for x in base]),
                             **{"limit_better_by_%.1fx_SL" % X: dict(fill_rate=round(100.0 * len(var[X]) / len(base), 1), **rstats([x[0] for x in var[X]], [x[1] for x in var[X]])) for X in (0.1, 0.2, 0.3)})
    acct_sum = {a: dict(trades=len(v), net_usd=round(sum(r["net_usd"] for r in v), 2), sources=dict(collections.Counter(r["source"] for r in v)),
                        first=min((r.get("entry_utc") or r.get("exit_utc") or "~") for r in v), last=max((r.get("exit_utc") or "") for r in v)) for a, v in by_acct.items()}
    now = RL.iso(time.time())
    RL.wj(OUT + "/ledger-scorecard.json", dict(schema="abutron.ledger.scorecard.v1", generated_at=now, coverage=dict(cov), accounts=acct_sum,
                                                sources=sc, ranked_by_net_usd=ranked, source_by_account={"%s|%s" % k: card(v) for k, v in by_sa.items()},
                                                notes=["Ultima rows are estimates (last floating P/L seen by the copier); JustMarkets has no closed-deal history on the server",
                                                       "FP_UNATTRIBUTED = closed deals on the retired FP demos with no copier/engine receipt (V9 EA before 24 Nov, manual, or other)",
                                                       "R only where the SL is known (runner/copier/engine request)"]))
    RL.wj(OUT + "/ledger-loss-analysis.json", dict(schema="abutron.ledger.loss_analysis.v1", generated_at=now, per_source=lp, tg_better_price_in_sample=bp,
                                                    tg_history_replay=rep))
    RL.wj(OUT + "/ledger-state.json", state)
    print(json.dumps(dict(ok=not errors, runtime_s=round(time.time() - t0, 1), ledger_rows=len(rows), coverage=dict(cov), errors=errors[:5])))

if __name__ == "__main__":
    main()
