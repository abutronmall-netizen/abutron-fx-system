#!/usr/bin/env python3
"""ABUTRON IC scalp PAPER book (M1/M5) - AF scalp, 3 Dec 2026.

PAPER / SHADOW ONLY. Sends NO orders: this file never writes to the MT5 Files dir, never touches the CRM db,
never imports the IC runner. It READS the IC feed JSON (bars+quotes) and the EA account file (BALANCE + SPEC rows
only), simulates fills on live bid/ask, and appends to <runner dir>/scalp-paper.jsonl.
Own state: /var/lib/abutron-ic-scalp-paper/<acct>/state.json. Kill: touch /var/lib/abutron-ic-scalp-paper/<acct>/PAUSE.
Variants come from the M1/M5 backtest in /workspace/ic-scalp/bt (IC Raw costs). V4 is a known-negative M1 control.
"""
import json, math, os, sys, time, datetime as dt
from zoneinfo import ZoneInfo
from pathlib import Path

ACCT = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("ABUTRON_IC_ACCT", "")
CID = os.environ.get("ABUTRON_IC_CID", "")
if ACCT not in ("9310", "9839") or not CID:
    sys.exit("bad account/cid")
RUNNER = Path("/var/lib/abutron-ic-demo-%s" % ACCT)
FEED = RUNNER / "feed" / ("%s.json" % CID)
ACCFILE = Path("/var/lib/private/abutron-client-mt5-%s/terminal/MQL5/Files/ABXIC_TRADE_ACCOUNT_V1.txt" % CID)
LOG = RUNNER / "scalp-paper.jsonl"
SDIR = Path("/var/lib/abutron-ic-scalp-paper") / ACCT
STATE = SDIR / "state.json"
RISK_PCT = float(os.environ.get("ABUTRON_SCALP_PAPER_RISK_PCT", "2.0"))
COMM_PER_LOT = {"XAUUSD": 7.0, "DE40": 0.0, "USTEC": 0.0}     # IC Raw: $7/lot RT on metals; indices commission-free
SLIP = {"XAUUSD": 0.03, "DE40": 0.3, "USTEC": 0.45}
PER = {"M1": 60, "M5": 300, "M15": 900, "H1": 3600}
VARIANTS = [
    # name, symbol, tf, entry, session UTC [h0,h1), sl_atr, rr, max_hold_s, note
    dict(name="V1_DE40_M5_EMAX_M15H1_LONDON", sym="DE40", tf="M5", entry="ema9x21", s0=7, s1=11, k=2.5, rr=1.5, hold=10800,
         bt="all +0.096R OOS +0.104R 1.2/day PF1.19"),
    dict(name="V2_DE40_M5_EMAX_M15H1_LONNY", sym="DE40", tf="M5", entry="ema9x21", s0=7, s1=16, k=2.5, rr=1.5, hold=10800,
         bt="all +0.094R OOS +0.068R 1.5/day PF1.20"),
    dict(name="V3_XAU_M5_DONCH20_M15H1_NY", sym="XAUUSD", tf="M5", entry="donch20", s0=12, s1=16, k=2.5, rr=2.0, hold=10800,
         bt="all +0.017R OOS +0.066R 1.3/day (breakeven)"),
    dict(name="V4_XAU_M1_EMAX_M15H1_LONNY_CONTROL", sym="XAUUSD", tf="M1", entry="ema9x21", s0=7, s1=16, k=1.5, rr=1.5, hold=3600,
         bt="CONTROL: all -0.189R OOS -0.034R 5.7/day (loses after costs)"),
]


def now_iso():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def log(rec):
    rec = dict(rec, ts_utc=now_iso(), acct="IC-DEMO-%s" % ACCT, mode="PAPER", orders_sent=0)
    with open(LOG, "a") as f:
        f.write(json.dumps(rec, separators=(",", ":")) + "\n")


def ema(x, n):
    a = 2.0 / (n + 1); out = []; e = None
    for v in x:
        e = v if e is None else e + a * (v - e); out.append(e)
    return out


def atr(b, n=14):
    out = []; a = None; pc = None
    for r in b:
        tr = r["high"] - r["low"] if pc is None else max(r["high"] - r["low"], abs(r["high"] - pc), abs(r["low"] - pc))
        a = tr if a is None else a + (tr - a) / n; out.append(a); pc = r["close"]
    return out


def closed(bars, tf, ref):
    return [b for b in bars if b["time"] + PER[tf] <= ref]


def trend(bars):
    if len(bars) < 60:
        return 0
    c = [b["close"] for b in bars]; e20 = ema(c, 20)[-1]; e50 = ema(c, 50)[-1]
    if e20 > e50 and c[-1] > e50: return 1
    if e20 < e50 and c[-1] < e50: return -1
    return 0


def signal(v, bars):
    if len(bars) < 60:
        return 0
    c = [b["close"] for b in bars]
    if v["entry"] == "ema9x21":
        f, s = ema(c, 9), ema(c, 21)
        if f[-1] > s[-1] and f[-2] <= s[-2]: return 1
        if f[-1] < s[-1] and f[-2] >= s[-2]: return -1
    elif v["entry"] == "donch20":
        hh = max(b["high"] for b in bars[-21:-1]); ll = min(b["low"] for b in bars[-21:-1])
        hh2 = max(b["high"] for b in bars[-22:-2]); ll2 = min(b["low"] for b in bars[-22:-2])
        if c[-1] > hh and c[-2] <= hh2: return 1
        if c[-1] < ll and c[-2] >= ll2: return -1
    return 0


def read_account():
    """BALANCE/EQUITY/SPEC only; nothing else from the file is kept or logged."""
    if time.time() - ACCFILE.stat().st_mtime > 180:
        raise RuntimeError("ACCOUNT_FILE_STALE")
    bal = eq = None; specs = {}
    for ln in ACCFILE.read_text().splitlines():
        r = ln.split("\t")
        if r[0] == "BALANCE" and len(r) == 2: bal = float(r[1])
        elif r[0] == "EQUITY" and len(r) == 2: eq = float(r[1])
        elif r[0] == "SPEC" and len(r) == 18:
            specs[r[1]] = dict(tick_size=float(r[4]), tvl=float(r[5]), tvp=float(r[6]), vmin=float(r[7]), vmax=float(r[8]), step=float(r[9]))
    if bal is None:
        raise RuntimeError("NO_BALANCE")
    return bal, eq if eq is not None else bal, specs


def size(sym, sd, bal, specs):
    sp = specs.get(sym)
    if not sp:
        return None, None, "NO_SPEC"
    per_lot = sd / sp["tick_size"] * sp["tvl"]
    raw = bal * RISK_PCT / 100.0 / per_lot
    lot = math.floor(raw / sp["step"] + 1e-9) * sp["step"]
    flag = None
    if lot < sp["vmin"]:
        lot = sp["vmin"]; flag = "BELOW_MIN_LOT_AT_%gPCT:paper_uses_min_lot_risk_%.1fPCT" % (RISK_PCT, lot * per_lot * 100 / bal)
    lot = min(lot, sp["vmax"], 0.10 if sym == "XAUUSD" else 5.0)
    return round(lot, 2), per_lot, flag


def pnl_usd(sym, price_move, lot, specs):
    sp = specs.get(sym) or {}
    tv = sp.get("tvp") if price_move > 0 else sp.get("tvl")
    if not tv:
        return None
    return price_move / sp["tick_size"] * tv * lot - COMM_PER_LOT[sym] * lot


# ---- V5: TikTok "5-min opening range -> M5 close outside -> M1 retest + strong close" on gold at the NY open (added 4 Dec 2026).
# Backtest /workspace/ic-scalp/orb (IC costs): IS(2023-01..2025-06) +0.047R, OOS(2025-07..2026-11) +0.112R, OOS @1.5x cost +0.083R,
# ~0.55 trades/day, 31% WR, max DD ~25R; 2025 alone -0.06R; @2x cost ~0. Rule: daily close > EMA9 & EMA21 -> longs only (< both -> shorts),
# OR = first M5 bar from 09:30 New York; break = M5 close beyond OR edge; entry = M1 bar touching within 1xATR14(M1) of the edge
# and closing beyond prior M1 high/low (<=3xATR from edge); stop = edge -/+ 1xATR; target 3R; entries 2 h after open; time exit open+5 h; 1/day.
V5 = dict(name="V5_XAU_NY_ORB5_RETEST_3R", sym="XAUUSD", bt="IS +0.047R OOS +0.112R (1.5x cost +0.083R) 0.55/day; borderline")


def daily_bias(d1, ref):
    b = [x for x in d1 if x["time"] + 86400 <= ref]
    if len(b) < 25:
        return 0
    c = [x["close"] for x in b]; e9 = ema(c, 9)[-1]; e21 = ema(c, 21)[-1]
    return 1 if c[-1] > e9 and c[-1] > e21 else (-1 if c[-1] < e9 and c[-1] < e21 else 0)


def orb_v5(st, feed, ref, q, bal, specs, acc_err, age):
    v = V5; name, sym = v["name"], v["sym"]
    ny = dt.datetime.fromtimestamp(ref, ZoneInfo("America/New_York"))
    if ny.weekday() >= 5:
        return
    t0 = int(ny.replace(hour=9, minute=30, second=0, microsecond=0).timestamp())
    if not (t0 + 360 <= ref <= t0 + 2 * 3600 + 180):
        return
    day = ny.strftime("%Y-%m-%d")
    if st.setdefault("v5_days", {}).get(day):
        return
    m1 = [b for b in closed(feed["bars"][sym]["M1"], "M1", ref)]
    a_all = atr(m1)
    idx = {b["time"]: i for i, b in enumerate(m1)}
    if t0 not in idx or any((t0 + 60 * j) not in idx for j in range(5)):
        return
    i0 = idx[t0]; orh = max(m1[i0 + j]["high"] for j in range(5)); orl = min(m1[i0 + j]["low"] for j in range(5))
    dirn = daily_bias(feed["bars"][sym]["D1"], ref)
    if dirn == 0:
        st["v5_days"][day] = "NO_DAILY_BIAS"; log(dict(event="PAPER_SKIP", reason="NO_DAILY_BIAS", variant=name, symbol=sym)); return
    L = orh if dirn == 1 else orl
    broken = False; trig_k = None
    for k in range(i0 + 5, len(m1)):
        b = m1[k]; p = m1[k - 1]; d = a_all[k]
        if b["time"] >= t0 + 7200:
            break
        if not broken:
            if (b["time"] - t0) % 300 == 240 and (b["close"] - L) * dirn > 0:
                broken = True
            continue
        if (b["close"] - L) * dirn < -d:
            broken = False; continue
        if dirn == 1:
            ok = min(b["low"], p["low"]) <= L + d and b["close"] > p["high"] and b["close"] > L and b["close"] - L <= 3 * d
        else:
            ok = max(b["high"], p["high"]) >= L - d and b["close"] < p["low"] and b["close"] < L and L - b["close"] <= 3 * d
        if ok:
            trig_k = k; break
    if trig_k is None:
        return
    b = m1[trig_k]; d = a_all[trig_k]
    base = dict(variant=name, symbol=sym, tf="M5OR/M1", side="BUY" if dirn == 1 else "SELL", or_high=orh, or_low=orl, level=L,
                bar=str(b["time"]), backtest=v["bt"])
    st["v5_days"][day] = "SIGNAL"
    mm = dt.datetime.fromtimestamp(ref, dt.timezone.utc).minute
    block = None
    if ref - (b["time"] + 60) > 150: block = "STALE_TRIGGER_%ds" % (ref - b["time"] - 60)
    elif mm >= 55 or mm < 5: block = "BLACKOUT_HH55_HH05"
    elif age > 120: block = "FEED_STALE_%ds" % age
    elif name in st["open"]: block = "ALREADY_OPEN"
    elif os.path.exists(SDIR / "PAUSE"): block = "PAUSED"
    elif acc_err: block = "ACCOUNT_" + acc_err
    elif sym not in q: block = "NO_QUOTE"
    if block:
        log(dict(event="PAPER_SKIP", reason=block, **base)); return
    bid, ask = q[sym]["bid"], q[sym]["ask"]; sprd = ask - bid
    entry = ask + SLIP[sym] if dirn == 1 else bid - SLIP[sym]
    stop = L - dirn * d + (sprd if dirn == -1 else 0.0)
    sd = (entry - stop) * dirn
    if sd <= 2 * (sprd + 2 * SLIP[sym] + 0.07):
        log(dict(event="PAPER_SKIP", reason="STOP_TOO_TIGHT_%.2f" % sd, **base)); return
    tp = entry + dirn * 3.0 * sd
    lot, per_lot, flag = size(sym, sd, bal, specs)
    oid = "%s-V5-%s" % (ACCT, b["time"])
    st["open"][name] = dict(id=oid, sym=sym, side=dirn, entry=entry, stop=stop, tp=tp, sd=sd, lot=lot, spread=sprd, t_open=time.time(),
                            hold=max(60, t0 + 5 * 3600 - ref), bar_from=b["time"] + 60, specs={sym: specs.get(sym)})
    log(dict(event="PAPER_OPEN", open_id=oid, entry=round(entry, 3), stop=round(stop, 3), take_profit=round(tp, 3), sl_dist=round(sd, 3),
             atr=round(d, 3), spread=round(sprd, 3), lot=lot, balance=bal,
             risk_usd=None if per_lot is None or lot is None else round(per_lot * lot, 2), lot_flag=flag, **base))


# ---- V6: TikTok 5-min opening range on USTEC (US100) at the NY open (added 4 Dec 2026, David 01:22 SAST).
# Backtest /workspace/ic-scalp/orb (HistData M1 2023-01..2026-11, IC avg spread 1.807 pt, slip 0.45/side, no commission):
# IS(2023-01..2025-06) +0.114R, OOS(2025-07..2026-11) +0.143R, OOS @1.5x cost +0.107R, all-period @2x cost +0.054R, ~0.52 trades/day,
# 37-40% WR, max DD ~20R (~10R last 6 months); by year 2023 -0.04R 2024 +0.26R 2025 +0.14R 2026 +0.11R.
# Rule: previous broker-day daily close above EMA9 & EMA21 -> longs only (below both -> shorts, else no trade). OR = first 5 M1 bars from
# 09:30 America/New_York (DST-aware). Break = M5 close beyond the OR edge on the long/short side. Entry = M1 bar that touched within 1xATR14(M1) of the
# edge and closes beyond the previous M1 high (long) / low (short), <= 3xATR from the edge, within 2 h of the open. Stop = lowest low (long) /
# highest high (short) of the last 10 M1 bars -/+ 0.1xATR (+spread for shorts); target 3R; time exit open+5 h; 1 trade/day. Entry at the next bar.
# The runners' HH:55-HH:05 order blackout is NOT applied to this paper rule (the backtest had none); a flag records when it would have blocked.
SCALP_NAME = "ABUTRON_IC_SCALP_V1.txt"
V6 = dict(name="V6_USTEC_NY_ORB5_RETEST_3R", sym="USTEC", bt="IS +0.114R OOS +0.143R (1.5x cost +0.107R) 0.52/day; best of the TikTok study")


def scalp_file():
    return ACCFILE.parent / SCALP_NAME


def load_scalp(ref_hint):
    """Returns (ref_gmt, bars{tf:[...]}, quote, spec) from the feed script's separate USTEC file, bar times converted server->UTC; or raises."""
    f = scalp_file()
    lines = f.read_text(encoding="utf-8-sig", errors="replace").replace("\r", "").split("\n")
    if len(lines) < 9 or lines[0] != "ABUTRON_IC_SCALP_V1" or lines[5] != "DEMO":
        raise RuntimeError("SCALP_HEADER")
    gmt = int(lines[6]); end = [x for x in lines if x.startswith("END\t")]
    rows = [x.split("\t") for x in lines[7:] if x and not x.startswith("END\t")]
    if not end or int(end[-1].split("\t")[1]) != len(rows):
        raise RuntimeError("SCALP_COUNT")
    al = ACCFILE.read_text(errors="replace").replace("\r", "").split("\n")
    off = int(round(int(al[3]) / 1800.0)) * 1800          # broker server offset (IC UTC+2/+3), same rule as the runner
    bars = {}; quote = None; spec = None
    for r in rows:
        if r[0] == "BAR" and len(r) == 8 and r[1] == "USTEC":
            bars.setdefault(r[2], []).append(dict(time=int(r[3]) - off, open=float(r[4]), high=float(r[5]), low=float(r[6]), close=float(r[7])))
        elif r[0] == "QUOTE" and len(r) == 6:
            quote = dict(bid=float(r[4]), ask=float(r[5]))
        elif r[0] == "SPEC" and len(r) == 16 and r[1] == "US100":
            spec = dict(tick_size=float(r[5]), tvl=float(r[8]), tvp=float(r[7]), vmin=float(r[9]), vmax=float(r[10]), step=float(r[11]))
    return gmt, bars, quote, spec


def orb_v6(st, feed, ref, q, bal, specs, acc_err, age, scalp_err):
    v = V6; name, sym = v["name"], v["sym"]
    ny = dt.datetime.fromtimestamp(ref, ZoneInfo("America/New_York"))
    if ny.weekday() >= 5:
        return
    t0 = int(ny.replace(hour=9, minute=30, second=0, microsecond=0).timestamp())
    if not (t0 + 360 <= ref <= t0 + 2 * 3600 + 180):
        return
    day = ny.strftime("%Y-%m-%d")
    if st.setdefault("v6_days", {}).get(day):
        return
    if scalp_err or sym not in feed["bars"] or "M1" not in feed["bars"][sym]:
        if st.setdefault("v6_skip_logged", {}).get(day) != scalp_err:
            st["v6_skip_logged"][day] = scalp_err; log(dict(event="PAPER_SKIP", reason="SCALP_FEED_" + str(scalp_err), variant=name, symbol=sym))
        return
    m1 = closed(feed["bars"][sym]["M1"], "M1", ref)
    a_all = atr(m1)
    idx = {b["time"]: i for i, b in enumerate(m1)}
    if t0 not in idx or any((t0 + 60 * j) not in idx for j in range(5)):
        return
    i0 = idx[t0]; orh = max(m1[i0 + j]["high"] for j in range(5)); orl = min(m1[i0 + j]["low"] for j in range(5))
    dirn = daily_bias(feed["bars"][sym]["D1"], ref)
    if dirn == 0:
        st["v6_days"][day] = "NO_DAILY_BIAS"; log(dict(event="PAPER_SKIP", reason="NO_DAILY_BIAS", variant=name, symbol=sym)); return
    L = orh if dirn == 1 else orl
    broken = False; trig_k = None
    for k in range(i0 + 5, len(m1)):
        b = m1[k]; p = m1[k - 1]; d = a_all[k]
        if b["time"] >= t0 + 7200:
            break
        if not broken:
            if (b["time"] - t0) % 300 == 240 and (b["close"] - L) * dirn > 0:
                broken = True
            continue
        if (b["close"] - L) * dirn < -d:
            broken = False; continue
        if dirn == 1:
            ok = min(b["low"], p["low"]) <= L + d and b["close"] > p["high"] and b["close"] > L and b["close"] - L <= 3 * d
        else:
            ok = max(b["high"], p["high"]) >= L - d and b["close"] < p["low"] and b["close"] < L and L - b["close"] <= 3 * d
        if ok:
            trig_k = k; break
    if trig_k is None:
        return
    b = m1[trig_k]; d = a_all[trig_k]
    mm = dt.datetime.fromtimestamp(ref, dt.timezone.utc).minute
    base = dict(variant=name, symbol=sym, tf="M5OR/M1", side="BUY" if dirn == 1 else "SELL", or_high=orh, or_low=orl, level=L,
                bar=str(b["time"]), backtest=v["bt"], runner_blackout_would_block=bool(mm >= 55 or mm < 5))
    st["v6_days"][day] = "SIGNAL"
    block = None
    if ref - (b["time"] + 60) > 150: block = "STALE_TRIGGER_%ds" % (ref - b["time"] - 60)
    elif age > 120: block = "FEED_STALE_%ds" % age
    elif name in st["open"]: block = "ALREADY_OPEN"
    elif os.path.exists(SDIR / "PAUSE"): block = "PAUSED"
    elif acc_err: block = "ACCOUNT_" + acc_err
    elif sym not in q: block = "NO_QUOTE"
    elif sym not in specs: block = "NO_SPEC"
    if block:
        log(dict(event="PAPER_SKIP", reason=block, **base)); return
    bid, ask = q[sym]["bid"], q[sym]["ask"]; sprd = ask - bid
    entry = ask + SLIP[sym] if dirn == 1 else bid - SLIP[sym]
    lows = m1[max(0, trig_k - 9):trig_k + 1]
    if dirn == 1: stop = min(x["low"] for x in lows) - 0.1 * d
    else: stop = max(x["high"] for x in lows) + 0.1 * d + sprd
    sd = (entry - stop) * dirn
    if sd <= 2 * (sprd + 2 * SLIP[sym]):
        log(dict(event="PAPER_SKIP", reason="STOP_TOO_TIGHT_%.2f" % sd, **base)); return
    tp = entry + dirn * 3.0 * sd
    lot, per_lot, flag = size(sym, sd, bal, specs)
    oid = "%s-V6-%s" % (ACCT, b["time"])
    st["open"][name] = dict(id=oid, sym=sym, side=dirn, entry=entry, stop=stop, tp=tp, sd=sd, lot=lot, spread=sprd, t_open=time.time(),
                            hold=max(60, t0 + 5 * 3600 - ref), bar_from=b["time"] + 60, specs={sym: specs.get(sym)})
    log(dict(event="PAPER_OPEN", open_id=oid, entry=round(entry, 3), stop=round(stop, 3), take_profit=round(tp, 3), sl_dist=round(sd, 3),
             atr=round(d, 3), spread=round(sprd, 3), lot=lot, balance=bal,
             risk_usd=None if per_lot is None or lot is None else round(per_lot * lot, 2), lot_flag=flag, **base))


def main():
    SDIR.mkdir(parents=True, exist_ok=True)
    st = json.loads(STATE.read_text()) if STATE.exists() else {"open": {}, "seen": {}, "days": {}, "closed": []}
    feed = json.loads(FEED.read_text())
    ref = dt.datetime.fromisoformat(feed["checked_at_utc"].replace("Z", "+00:00")).timestamp()
    age = time.time() - ref
    try:
        bal, eq, specs = read_account()
    except Exception as e:  # noqa: BLE001
        bal, eq, specs = None, None, {}
        acc_err = type(e).__name__ + ":" + str(e)[:80]
    else:
        acc_err = None
    q = feed.get("quotes", {})
    scalp_err = None
    try:
        s_gmt, s_bars, s_quote, s_spec = load_scalp(ref)
        if time.time() - s_gmt > 90: raise RuntimeError("STALE_%ds" % (time.time() - s_gmt))
        if s_quote and s_spec and all(s_bars.get(k) for k in ("M1", "D1")):
            feed.setdefault("bars", {})["USTEC"] = s_bars; q["USTEC"] = s_quote; specs["USTEC"] = s_spec
            ref6 = s_gmt
        else:
            raise RuntimeError("INCOMPLETE")
    except Exception as e:  # noqa: BLE001
        scalp_err = type(e).__name__ + ":" + str(e)[:60]; ref6 = ref
    # ---- manage open paper positions on closed M1 bars + current quote
    for name, p in list(st["open"].items()):
        sym = p["sym"]
        if sym not in feed["bars"] or "M1" not in feed["bars"][sym]:
            continue                                   # e.g. USTEC feed file temporarily missing: keep the paper position, retry next run
        m1 = closed(feed["bars"][sym]["M1"], "M1", ref)
        exit_px = None; why = None
        for b in m1:
            if b["time"] < p["bar_from"]:
                continue
            sprd = p["spread"]
            if p["side"] == 1:
                if b["low"] <= p["stop"]: exit_px, why = p["stop"] - SLIP[sym], "SL"; break
                if b["high"] >= p["tp"]: exit_px, why = p["tp"], "TP"; break
            else:
                if b["high"] + sprd >= p["stop"]: exit_px, why = p["stop"] + SLIP[sym], "SL"; break
                if b["low"] + sprd <= p["tp"]: exit_px, why = p["tp"], "TP"; break
            p["bar_from"] = b["time"] + 60
        if exit_px is None and time.time() - p["t_open"] >= p["hold"] and sym in q:
            exit_px = q[sym]["bid"] - SLIP[sym] if p["side"] == 1 else q[sym]["ask"] + SLIP[sym]; why = "TIME"
        if exit_px is not None:
            mv = (exit_px - p["entry"]) * p["side"]
            r = mv / p["sd"]; usd = pnl_usd(sym, mv, p["lot"], p["specs"])
            day = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
            d = st["days"].setdefault(day, {}).setdefault(name, {"n": 0, "w": 0, "R": 0.0, "usd": 0.0})
            d["n"] += 1; d["w"] += 1 if mv > 0 else 0; d["R"] = round(d["R"] + r, 3); d["usd"] = round(d["usd"] + (usd or 0), 2)
            log(dict(event="PAPER_CLOSE", variant=name, symbol=sym, side="BUY" if p["side"] == 1 else "SELL", exit_reason=why,
                     entry=p["entry"], exit=round(exit_px, 3), lot=p["lot"], R=round(r, 3), pnl_usd=None if usd is None else round(usd, 2),
                     held_min=round((time.time() - p["t_open"]) / 60, 1), open_id=p["id"]))
            st["closed"] = (st["closed"] + [dict(variant=name, R=round(r, 3), usd=usd, t=time.time())])[-500:]
            del st["open"][name]
    # ---- new signals on freshly closed bars
    hh = dt.datetime.fromtimestamp(ref, dt.timezone.utc).hour; mm = dt.datetime.fromtimestamp(ref, dt.timezone.utc).minute
    for v in VARIANTS:
        name, sym, tf = v["name"], v["sym"], v["tf"]
        bars = closed(feed["bars"][sym][tf], tf, ref)
        if not bars:
            continue
        key = str(bars[-1]["time"])
        if st["seen"].get(name) == key:
            continue
        st["seen"][name] = key
        if ref - (bars[-1]["time"] + PER[tf]) > PER[tf]:      # last closed bar not fresh (market closed / stale)
            continue
        sig = signal(v, bars)
        if not sig:
            continue
        tr = trend(closed(feed["bars"][sym]["M15"], "M15", ref)); th = trend(closed(feed["bars"][sym]["H1"], "H1", ref))
        base = dict(variant=name, symbol=sym, tf=tf, side="BUY" if sig == 1 else "SELL", m15=tr, h1=th, bar=key, backtest=v["bt"])
        block = None
        if not (tr == th == sig): block = "TREND_NOT_ALIGNED"
        elif not (v["s0"] <= hh < v["s1"]): block = "OUT_OF_SESSION"
        elif mm >= 55 or mm < 5: block = "BLACKOUT_HH55_HH05"
        elif age > 120: block = "FEED_STALE_%ds" % age
        elif name in st["open"]: block = "ALREADY_OPEN"
        elif os.path.exists(SDIR / "PAUSE"): block = "PAUSED"
        elif acc_err: block = "ACCOUNT_" + acc_err
        elif sym not in q: block = "NO_QUOTE"
        day = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
        dn = st["days"].get(day, {}).get(name, {}).get("opened", 0)
        if not block and dn >= 12: block = "MAX_12_DAY"
        if block:
            if block not in ("OUT_OF_SESSION",):
                log(dict(event="PAPER_SKIP", reason=block, **base))
            continue
        a = atr(bars)[-1]; sd = v["k"] * a
        bid, ask = q[sym]["bid"], q[sym]["ask"]; sprd = ask - bid
        entry = ask + SLIP[sym] if sig == 1 else bid - SLIP[sym]
        stop = entry - sig * sd; tp = entry + sig * v["rr"] * sd
        lot, per_lot, flag = size(sym, sd, bal, specs)
        oid = "%s-%s-%s" % (ACCT, name.split("_")[0], key)
        st["open"][name] = dict(id=oid, sym=sym, side=sig, entry=entry, stop=stop, tp=tp, sd=sd, lot=lot, spread=sprd,
                                t_open=time.time(), hold=v["hold"], bar_from=bars[-1]["time"] + PER[tf], specs={sym: specs.get(sym)})
        st["days"].setdefault(day, {}).setdefault(name, {"n": 0, "w": 0, "R": 0.0, "usd": 0.0})["opened"] = dn + 1
        log(dict(event="PAPER_OPEN", open_id=oid, entry=round(entry, 3), stop=round(stop, 3), take_profit=round(tp, 3),
                 sl_dist=round(sd, 3), atr=round(a, 3), spread=round(sprd, 3), lot=lot, balance=bal,
                 risk_usd=None if per_lot is None or lot is None else round(per_lot * lot, 2), lot_flag=flag, **base))
    orb_v5(st, feed, ref, q, bal, specs, acc_err, age)
    try:
        orb_v6(st, feed, ref6, q, bal, specs, acc_err, time.time() - ref6, scalp_err)
    except Exception as e:  # noqa: BLE001
        log(dict(event="PAPER_ERROR", error="V6:" + type(e).__name__ + ":" + str(e)[:160]))
    st["heartbeat"] = dict(ts_utc=now_iso(), feed_age_s=round(age, 1), balance=bal, open=list(st["open"]), account_error=acc_err)
    tmp = STATE.with_suffix(".tmp"); tmp.write_text(json.dumps(st, indent=1)); tmp.replace(STATE)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        try:
            log(dict(event="PAPER_ERROR", error=type(e).__name__ + ":" + str(e)[:200]))
        finally:
            sys.exit(0)
