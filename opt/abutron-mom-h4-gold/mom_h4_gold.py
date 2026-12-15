#!/usr/bin/env python3
"""MOM-H4 on XAUUSD, IC Markets DEMO accounts 9839 + 9310 only (David 12 Dec 2026 t759u "ONLY GOLD").

Rule exactly as backtested (/workspace/entry-search, MOM_H4_e9_21_htf_k1.5_rr3, XAUUSD):
  H4 bars aligned to UTC (00/04/08/12/16/20), built from M5. EMA9/EMA21 cross at the H4 close. Buy only if close > EMA50 and EMA50 > EMA50 five H4 bars
  ago (sell mirrored). Entry at market at the next M5 bar open after the H4 bucket. SL = 1.5 x ATR14 (Wilder) of the H4 signal bar, TP = 3R.
  One position set per account; signals are ignored while a MOM-H4 trade is open. Skip if the stop < 3 x round-trip cost.
Live differences (documented): the order is sent a few minutes after the H4 close (service fires at :07/:37), SL/TP are laid out from the live fill price
with the same 1.5 x ATR / 3R distances; the 7-day time stop cannot be executed (the ABXIC EA bridge has no close action) - a TIME_STOP_DUE event is logged instead.

Order path = the existing IC demo runner's (ic_demo_runner.py): CRM guard + portal switch (apex_trade_controls.desired_enabled), EA account file guard,
equity ladder (/opt/abutron-lot-ladder), ladder risk/margin guards, send_request() -> ABXIC_ORDER_REQ_V1 file -> AbutronICDemoTraderV1 -> ABXIC_ORDER_ACK_V1.
REQUEST/ACK rows go to the account's orders.jsonl (same ledger the runner and its alerts read), ladder_trades.jsonl and decisions.jsonl.
Never closes or modifies positions. Never touches Research OS settings. DEMO only (the runner hard-refuses anything but IC / DEMO / ICMarketsSC-Demo).
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
import os
import sys
import time
from decimal import Decimal as D, ROUND_FLOOR
from pathlib import Path

import numpy as np

SYM = "XAUUSD"
CAND_SYM = "XAUUSD.r"                      # runner's MACROSS name for IC XAUUSD
H4 = 14400
EMA_F, EMA_S, EMA_T, SLOPE = 9, 21, 50, 5
K_ATR, RR = 1.5, 3.0
HOLD_S = 7 * 86400
COST = (0.35, 4200.0)                      # round-trip cost (price units) at reference price, scaled by price level (as in the backtest)
MIN_RISK_X = 3.0
HIST = os.environ.get("MH4_HIST", "/var/lib/abutron-research-cycle/history")
ARCH_CSV = os.environ.get("MH4_ARCH", "/var/lib/abutron-research-os/bars/ic_markets/XAUUSD-M5.csv")
STATE_DIR = Path(os.environ.get("MH4_STATE", "/var/lib/abutron-mom-h4-gold"))
RUNNER = os.environ.get("MH4_RUNNER", "/opt/abutron-ic-demo-trading/ic_demo_runner.py")
ACCT = os.environ.get("MH4_ACCT", "")             # one service instance per account (9839 or 9310)
WINDOW_MIN_S, WINDOW_MAX_S = 120, 2400     # send between 2 and 40 minutes after the entry bar opens
EA_MAX_OPEN = 3                            # runner's documented EA cap (EA source says 4, runner treats 3)
MAX_DRIFT_X = 0.25                         # skip if live price is > 0.25 x stop distance away from the backtest entry price (bar open)
MAX_SPREAD_X = 0.10


# ============================================================ data (identical to /workspace/entry-search/prep.py)
def merge_m5(sources, weekend_filter=True):
    """sources: list of (t int64, a Nx4 [o,h,l,c]) in priority order (first wins per M5 bucket). -> t,o,h,l,c"""
    t = np.concatenate([(np.asarray(s[0], np.int64) // 300) * 300 for s in sources])
    a = np.concatenate([np.asarray(s[1], float).reshape(-1, 4) for s in sources])
    o = np.argsort(t, kind="stable"); t = t[o]; a = a[o]
    _, u = np.unique(t, return_index=True); t = t[u]; a = a[u]
    flat = (a[:, 1] == a[:, 2]) & (np.r_[np.nan, a[:-1, 3]] == a[:, 3])
    t = t[~flat]; a = a[~flat]
    if weekend_filter:
        wd = ((t // 86400) + 3) % 7
        hr = (t % 86400) // 3600
        wk = (wd == 5) | ((wd == 6) & (hr < 21)) | ((wd == 4) & (hr >= 22))
        t = t[~wk]; a = a[~wk]
    return dict(t=t, o=a[:, 0].copy(), h=a[:, 1].copy(), l=a[:, 2].copy(), c=a[:, 3].copy())


def load_sources(extra_tail=None):
    srcs = []
    for f in ("m5_%s.npz", "live_m5_%s.npz", "backfill_m5_%s.npz"):
        p = os.path.join(HIST, f % SYM)
        if os.path.exists(p):
            d = np.load(p); srcs.append((d["t"].astype(np.int64), d["a"].astype(float)))
    try:                                    # IC archive written by Research OS (newer than the history files)
        rows = np.loadtxt(ARCH_CSV, delimiter=",", ndmin=2)
        if len(rows): srcs.append((rows[:, 0].astype(np.int64), rows[:, 1:5]))
    except (OSError, ValueError):
        pass
    if extra_tail is not None and len(extra_tail[0]):
        srcs.append(extra_tail)             # freshest closed M5 bars from the IC terminal bars file
    return srcs


def load_m5(extra_tail=None):
    return merge_m5(load_sources(extra_tail))


# ============================================================ indicators (same arithmetic as engine.py)
def ema(x, n):
    a = 2.0 / (n + 1); out = np.empty(len(x)); out[0] = x[0]
    for i in range(1, len(x)): out[i] = a * x[i] + (1 - a) * out[i - 1]
    return out


def atr(h, l, c, n=14):
    m = len(h); out = np.empty(m); a = h[0] - l[0]
    for i in range(m):
        pc = c[i - 1] if i > 0 else c[0]
        tr = max(h[i] - l[i], abs(h[i] - pc), abs(l[i] - pc))
        a = tr if i == 0 else (a * (n - 1) + tr) / n
        out[i] = a
    return out


def resample(b, sec):
    k = b["t"] // sec; idx = np.flatnonzero(np.r_[True, k[1:] != k[:-1]]); end = np.r_[idx[1:], len(k)]
    return dict(t=k[idx] * sec, o=b["o"][idx], h=np.maximum.reduceat(b["h"], idx), l=np.minimum.reduceat(b["l"], idx), c=b["c"][end - 1],
                end5=end, tend=b["t"][end - 1] + 300)


def trend_vec(c, n=EMA_T, slope=SLOPE):
    e = ema(c, n); prev = np.r_[np.full(slope, np.nan), e[:-slope]]
    up = (c > e) & (e > prev); dn = (c < e) & (e < prev)
    return up.astype(np.int8) - dn.astype(np.int8), e


def h4_state(m5):
    x = resample(m5, H4)
    ef = ema(x["c"], EMA_F); es = ema(x["c"], EMA_S); d = np.sign(ef - es)
    pd_ = np.r_[0, d[:-1]]; cross = (d != pd_) & (pd_ != 0)
    cross_dir = np.where(cross, d, 0).astype(np.int64)
    tr, e50 = trend_vec(x["c"])
    x.update(atr=atr(x["h"], x["l"], x["c"], 14), ef=ef, es=es, e50=e50, trend=tr, cross=cross_dir,
             sig=np.where(cross_dir == tr, cross_dir, 0).astype(np.int64))
    return x


def signals_all(m5, x=None):
    """every raw signal whose entry bar exists: dict(j, bucket_t, side, atr, dist, entry_i, entry_t, entry_open, entry_close)"""
    x = h4_state(m5) if x is None else x
    out = []
    for j in np.flatnonzero(x["sig"] != 0):
        ei = int(x["end5"][j])
        if ei >= len(m5["t"]): continue
        out.append(dict(j=int(j), bucket_t=int(x["t"][j]), side=int(x["sig"][j]), atr=float(x["atr"][j]), dist=K_ATR * float(x["atr"][j]),
                        entry_i=ei, entry_t=int(m5["t"][ei]), entry_open=float(m5["o"][ei]), entry_close=float(m5["c"][ei]), h4_close=float(x["c"][j])))
    return out


def cost_px(price):
    return COST[0] * price / COST[1]


def simulate_book(sigs, m5, hold_bars=2016):
    """offline only (parity test): one position at a time + 3x-cost rule + SL/TP/time-stop exactly like engine.sim. -> list of trades with R"""
    o, h, l, c = m5["o"], m5["h"], m5["l"], m5["c"]; n = len(o); last = -1; out = []
    for s in sigs:
        e = s["entry_i"]
        if e <= last or e >= n: continue
        E = s["entry_open"]; sd = s["side"]; dist = s["dist"]; SL = E - sd * dist; TP = E + sd * RR * dist; risk = abs(E - SL); cp = cost_px(c[e])
        if risk <= 0 or risk < MIN_RISK_X * cp: continue
        res = None; j = e; end = min(n - 1, e + hold_bars)
        while j <= end:
            if sd == 1:
                if l[j] <= SL: res = (SL - E) / risk; break
                if h[j] >= TP and (j > e or c[j] >= TP): res = (TP - E) / risk; break
            else:
                if h[j] >= SL: res = (E - SL) / risk; break
                if l[j] <= TP and (j > e or c[j] <= TP): res = (E - TP) / risk; break
            j += 1
        if res is None:
            j = end; res = (c[j] - E) * sd / risk
        last = j
        out.append(dict(entry_t=s["entry_t"], side=sd, entry=E, dist=dist, R=res - cp / risk, exit_i=j))
    return out


def state_summary(m5, x=None):
    """current signal state for reports: last cross (any direction), last accepted signal, trend now, pending entry"""
    x = h4_state(m5) if x is None else x
    ci = np.flatnonzero(x["cross"] != 0); si = np.flatnonzero(x["sig"] != 0)
    iso = lambda t: dt.datetime.fromtimestamp(int(t), dt.timezone.utc).strftime("%Y-%m-%d %H:%MZ")
    s = dict(last_h4_bucket=iso(x["t"][-1]), last_bar_utc=iso(m5["t"][-1]), h4_close=float(x["c"][-1]), ema9=float(x["ef"][-1]), ema21=float(x["es"][-1]),
             ema50=float(x["e50"][-1]), atr14=float(x["atr"][-1]), trend_now=int(x["trend"][-1]), ema9_vs_21=("above" if x["ef"][-1] > x["es"][-1] else "below"))
    if len(ci):
        j = int(ci[-1]); s["last_cross"] = dict(bucket_close=iso(x["t"][j] + H4), dir=("UP" if x["cross"][j] == 1 else "DOWN"), trend_ok=bool(x["sig"][j] != 0),
                                                 close=float(x["c"][j]), ema50=float(x["e50"][j]), bars_ago=int(len(x["t"]) - 1 - j))
    if len(si):
        j = int(si[-1]); s["last_signal"] = dict(bucket_close=iso(x["t"][j] + H4), side=("BUY" if x["sig"][j] == 1 else "SELL"), atr=float(x["atr"][j]),
                                                  stop_dist=K_ATR * float(x["atr"][j]), bars_ago=int(len(x["t"]) - 1 - j),
                                                  entry_bar_exists=bool(int(x["end5"][j]) < len(m5["t"])))
    return s


# ============================================================ logging / state
def now_iso(t=None):
    return dt.datetime.fromtimestamp(time.time() if t is None else t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(rec):
    rec = dict(rec, ts_utc=now_iso())
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with open(STATE_DIR / "events.jsonl", "a") as fh: fh.write(json.dumps(rec, default=str) + "\n")
    print(json.dumps(rec, default=str), flush=True)


def load_state(acct):
    p = STATE_DIR / ("state-%s.json" % acct)
    try: return json.loads(p.read_text())
    except (OSError, ValueError): return {"signals": {}, "legs": []}


def save_state(acct, st):
    p = STATE_DIR / ("state-%s.json" % acct); tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(st, indent=1, default=str)); os.replace(tmp, p)


# ============================================================ runner bridge (the existing order path)
def load_runner(acct):
    # ABUTRON_IC_CID / ABUTRON_DATA_ROOT / ABUTRON_IC_IGNORE_MAGICS come from this unit's env file (copied from the account's runner unit)
    if len(os.environ.get("ABUTRON_IC_CID", "")) != 32 or acct not in ("9839", "9310"): raise RuntimeError("CID_OR_ACCT_NOT_SET")
    spec = importlib.util.spec_from_file_location("icr_" + acct, RUNNER)
    R = importlib.util.module_from_spec(spec); sys.modules["icr_" + acct] = R; spec.loader.exec_module(R)
    return R


def ladder_mod():
    if "/opt/abutron-lot-ladder" not in sys.path: sys.path.insert(0, "/opt/abutron-lot-ladder")
    import lot_ladder
    return lot_ladder


def is_mine(pos, st):
    """a broker position is a MOM-H4 leg if its ticket was returned in an ack, or side/sl/tp equal what we sent (after the send time)"""
    for lg in st["legs"]:
        if pos["ticket"] in (lg.get("order"), lg.get("deal"), lg.get("ticket")): return True
        if (pos["side"] == lg["side"] and abs(pos["sl"] - lg["sl"]) < 0.005 and abs(pos["tp"] - lg["tp"]) < 0.005 and pos["t"] >= lg["sent_utc"] - 30
                and abs(pos["volume"] - lg["volume"]) < 1e-9):
            return True
    return False


def reconcile(acct, R, a, st, now):
    """track our legs: open / closed (with deal result) / time-stop due. Read-only."""
    mine = [p for p in a["positions"] if p["sym"] == SYM and is_mine(p, st)]
    open_t = {p["ticket"] for p in mine}
    ak = None
    for lg in st["legs"]:
        if lg.get("closed"): continue
        if lg.get("ack_status") is None:                 # ack arrived late?
            ak = R.acks() if ak is None else ak
            a_ = ak.get(lg["request_id"])
            if a_:
                lg.update(ack_status=a_["status"], ack_reason=a_["reason"], order=a_["order"], deal=a_["deal"], fill_price=a_["price"])
                R.jlog("orders.jsonl", dict(a_, kind="ACK", candidate_id="momh4gold-late", symbol=CAND_SYM, side=lg["side"]))
                if a_["status"] != "FILLED": lg["closed"] = True; continue
        p = next((q for q in mine if q["ticket"] in (lg.get("order"), lg.get("deal"), lg.get("ticket")) or (q["side"] == lg["side"] and abs(q["sl"] - lg["sl"]) < 0.005 and abs(q["tp"] - lg["tp"]) < 0.005)), None)
        if p is not None:
            lg["ticket"] = p["ticket"]; lg["seen_open"] = True
            if now - lg["sent_utc"] > HOLD_S and not lg.get("time_stop_flag"):
                lg["time_stop_flag"] = True
                log(dict(kind="TIME_STOP_DUE", acct=acct, ticket=p["ticket"], note="7-day time stop reached; EA bridge cannot close - SL/TP still active; close by hand if wanted"))
        elif lg.get("seen_open") or now - lg["sent_utc"] > 120:
            if not lg.get("seen_open"):
                lg["closed"] = True; log(dict(kind="LEG_NEVER_SEEN_OPEN", acct=acct, request_id=lg["request_id"], ack_status=lg.get("ack_status"))); continue
            ds = [d for d in a["deals"] if d["pos"] == str(lg.get("ticket") or lg.get("order")) and d["entry"] in (1, 3)]
            lg["closed"] = True
            lg["result_usd"] = round(sum(d["net"] for d in ds), 2) if ds else None
            lg["exit_price"] = ds[-1]["price"] if ds else None
            log(dict(kind="LEG_CLOSED", acct=acct, ticket=lg.get("ticket") or lg.get("order"), side=lg["side"], volume=lg["volume"], result_usd=lg["result_usd"], exit_price=lg["exit_price"]))
    return mine, open_t


def process_account(acct, sigs, m5, now, dry, replay=False):
    R = load_runner(acct)
    st = load_state(acct)
    ev = dict(kind="ACCOUNT_PASS", acct=acct)
    try:
        login, switch = R.crm()                       # hard guard: IC Markets / DEMO / ICMarketsSC-Demo / CONNECTED / owner approved
        a = R.read_account()                          # hard guard: EA GUARD OK, server ICMarketsSC-Demo, DEMO, fresh <= 30 s
    except R.Refuse as exc:
        log(dict(ev, decision="HOLD", reason="REFUSE_" + str(exc))); return st
    if R.FILES.stat().st_uid == 0:
        log(dict(ev, decision="HOLD", reason="TERMINAL_FILES_OWNER_UNEXPECTED")); return st
    uid, gid = R.FILES.stat().st_uid, R.FILES.stat().st_gid
    mine, open_t = reconcile(acct, R, a, st, now)
    save_state(acct, st)
    eq = float(a["equity"])
    ev.update(equity=round(eq, 2), currency=a["currency"], switch=switch.get("desired_enabled"), mine_open=len(mine))
    todo = [s for s in sigs if WINDOW_MIN_S <= now - s["entry_t"] <= WINDOW_MAX_S]
    if replay: todo = sigs[-1:]                       # dry-run test of the sizing/guard path on the latest historical signal; nothing is stored or sent
    for s in sigs[-1:]:                               # mark old, never-handled signals once
        sid = "XAUUSD-H4-%d-%s" % (s["bucket_t"], "BUY" if s["side"] == 1 else "SELL")
        if now - s["entry_t"] > WINDOW_MAX_S and sid not in st["signals"]:
            st["signals"][sid] = dict(status="EXPIRED_NOT_SENT", t=now_iso()); log(dict(ev, decision="HOLD", reason="SIGNAL_OUTSIDE_WINDOW", signal=sid))
    if not todo:
        log(dict(ev, decision="IDLE", reason="NO_SIGNAL_IN_WINDOW")); save_state(acct, st); return st
    for s in todo:
        side = "BUY" if s["side"] == 1 else "SELL"; sid = "XAUUSD-H4-%d-%s" % (s["bucket_t"], side)
        rec = dict(ev, signal=sid, side=side, h4_bucket=now_iso(s["bucket_t"]), entry_bar=now_iso(s["entry_t"]), atr14=round(s["atr"], 3), stop_dist=round(s["dist"], 3))
        prev = st["signals"].get(sid)
        if replay: prev = None; rec["replay"] = True
        if prev and prev.get("status") in ("SENDING", "SENT", "SKIP_TRADE_OPEN", "SKIP_COST", "EXPIRED_NOT_SENT"):
            continue
        if mine and not replay:
            st["signals"][sid] = dict(status="SKIP_TRADE_OPEN", t=now_iso()); log(dict(rec, decision="HOLD", reason="MOM_H4_TRADE_OPEN_SIGNAL_IGNORED")); continue
        cp = cost_px(s["entry_close"])
        if s["dist"] < MIN_RISK_X * cp:
            st["signals"][sid] = dict(status="SKIP_COST", t=now_iso()); log(dict(rec, decision="HOLD", reason="STOP_UNDER_3X_COST")); continue
        sp = a["specs"].get(SYM)
        if not sp or not (sp["bid"] > 0 and sp["ask"] > 0 and sp["volume_min"] > 0):
            log(dict(rec, decision="HOLD", reason="NO_XAUUSD_SPEC")); continue
        tick_utc = sp["tick_time_server"] - a["offset"]
        if abs(now - tick_utc) > 180 and not replay:
            log(dict(rec, decision="HOLD", reason="TICK_STALE_%ds" % abs(now - tick_utc))); continue
        if a["currency"] != "USD":
            log(dict(rec, decision="HOLD", reason="CURRENCY_NOT_USD_" + str(a["currency"]))); continue
        px = sp["ask"] if side == "BUY" else sp["bid"]
        if abs(px - s["entry_open"]) > MAX_DRIFT_X * s["dist"] and not replay:
            log(dict(rec, decision="HOLD", reason="ENTRY_DRIFT_%.2f_ABOVE_%.2f" % (abs(px - s["entry_open"]), MAX_DRIFT_X * s["dist"]))); continue
        if (sp["ask"] - sp["bid"]) > MAX_SPREAD_X * s["dist"]:
            log(dict(rec, decision="HOLD", reason="SPREAD_TOO_WIDE")); continue
        dg = sp["digits"]
        sl = round(px - s["side"] * s["dist"], dg); tp = round(px + s["side"] * RR * s["dist"], dg)
        # ---- equity ladder, per leg (David 11 Dec 2026): lot per leg + number of legs; guards on the total, legs dropped from the last backwards
        LL = ladder_mod()
        vmax = min(float(sp["volume_max"]), R.IC_EA_MAX_LOT.get(SYM, 0.0))
        lot = LL.ladder_lot(eq, float(sp["volume_min"]), float(sp["volume_step"]), vmax)
        band_lot, band_legs = LL.band(eq)
        slots = EA_MAX_OPEN - sum(1 for p in a["positions"] if p["magic"] == a["magic"])
        legs = min(band_legs, slots)
        if legs < 1:
            log(dict(rec, decision="HOLD", reason="EA_MAX_OPEN_FULL_RETRY_NEXT_RUN", open_same_magic=EA_MAX_OPEN - slots)); continue
        lpl = abs(px - sl) / sp["tick_size"] * sp["tick_value_loss"]       # loss per 1.0 lot at the stop
        mpl = R._ic_mpl(SYM)
        pr = a.get("prisk") or {}
        why = None
        if not mpl or mpl <= 0: why = "LADDER_MARGIN_UNKNOWN"
        elif len(pr) != len(a["positions"]) or not all(v[1] for v in pr.values()): why = "LADDER_OPEN_RISK_UNPROVEN"
        elif not a.get("other_risk_proved", True): why = "LADDER_OTHER_STRATEGY_RISK_UNPROVEN"
        if why:
            log(dict(rec, decision="HOLD", reason=why)); continue
        open_risk = sum(v[0] for v in pr.values()) + a.get("other_open_risk_usd", 0.0)
        free = a.get("margin_free")
        while legs >= 1:
            risk = legs * lot * lpl
            if risk > eq + 1e-9 or free is None or legs * mpl * lot > float(free) * 0.5 + 1e-9 or open_risk + risk > eq + 1e-9: legs -= 1
            else: break
        if legs < 1:
            log(dict(rec, decision="HOLD", reason="LADDER_GUARD_FAILED", lot=lot, lot_risk_usd=round(lot * lpl, 2), equity=round(eq, 2))); continue
        plan_info = dict(lot_per_leg=lot, legs=legs, band_legs=band_legs, risk_usd=round(legs * lot * lpl, 2), risk_pct=round(legs * lot * lpl * 100 / eq, 2), sl=sl, tp=tp, px=px)
        if replay or dry or os.environ.get("MH4_DRY_RUN", "0") == "1":
            log(dict(rec, decision="WOULD_SEND", reason="MH4_DRY_RUN_NOT_SENT", **plan_info)); continue
        if switch.get("desired_enabled") != 1:
            log(dict(rec, decision="WOULD_SEND", reason="PORTAL_SWITCH_OFF_NOT_SENT", **plan_info)); continue
        if (R.ROOT / "IC_TRADING_KILL").exists() or (STATE_DIR / "KILL").exists():
            log(dict(rec, decision="HOLD", reason="KILL_FILE", **plan_info)); continue
        st["signals"][sid] = dict(status="SENDING", t=now_iso(), plan=plan_info); save_state(acct, st)   # idempotence: never re-send after this point
        sent = []
        for k in range(legs):
            cand = dict(symbol=CAND_SYM, direction=side, stop_loss=sl, take_profit=tp, price=px, candidate_id="momh4gold-%s-%d-%s-leg%d" % (acct, s["bucket_t"], side, k + 1),
                        macross_entry_trigger="MOM_H4_GOLD", macross_leg_key="momh4gold-leg%d" % (k + 1), source="mom_h4_gold")
            plan = dict(volume=lot, estimated_stop_risk_usd=round(lot * lpl, 2), macross_lot_mode="mom_h4_gold_ladder")
            t_send = time.time()
            rid, ack = R.send_request(cand, plan, login, uid, gid)
            if ack:
                R.jlog("orders.jsonl", dict(ack, kind="ACK", candidate_id=cand["candidate_id"], symbol=CAND_SYM, side=side))
            R.jlog("ladder_trades.jsonl", dict(candidate_id=cand["candidate_id"], symbol=CAND_SYM, side=side, real_risk_pct=round(lot * lpl * 100 / eq, 3),
                                               stop_dist=round(abs(px - sl), 5), volume=lot, equity=round(eq, 2), source="mom_h4_gold", leg=k + 1, legs=legs))
            R.jlog("decisions.jsonl", dict(source="mom_h4_gold", candidate_id=cand["candidate_id"], symbol=CAND_SYM, decision="SENT", request_id=rid, ack=ack, plan=plan_info))
            lg = dict(request_id=rid, side=side, volume=lot, sl=sl, tp=tp, sent_utc=int(t_send), leg=k + 1, ack_status=(ack or {}).get("status"),
                      ack_reason=(ack or {}).get("reason"), order=(ack or {}).get("order"), deal=(ack or {}).get("deal"), fill_price=(ack or {}).get("price"))
            sent.append(lg)
            if lg["ack_status"] in ("FILLED", None): st["legs"].append(lg)    # rejected legs are never tracked as positions
            log(dict(rec, decision="SENT", leg=k + 1, request_id=rid, ack=ack, **plan_info))
            if not ack or ack.get("status") != "FILLED": break
        st["signals"][sid] = dict(status="SENT", t=now_iso(), plan=plan_info, filled=sum(1 for g in sent if g["ack_status"] == "FILLED"), legs=[g["request_id"] for g in sent])
        save_state(acct, st)
    save_state(acct, st)
    return st


def main(argv):
    mode = argv[1] if len(argv) > 1 else "run"
    dry = "--dry" in argv; replay = "--replay-last" in argv
    if mode == "status":
        m5 = load_m5(); x = h4_state(m5); print(json.dumps(state_summary(m5, x), indent=1)); return 0
    if ACCT not in ("9839", "9310"):
        print("MH4_ACCT must be 9839 or 9310"); return 2
    now = time.time(); tail = None
    try:                                                    # freshest closed IC M5 bars from this account's terminal file (read-only) fill any gap in the archive
        R = load_runner(ACCT); gmt, off, bars = R.read_bars()
        b5 = [b for b in (bars.get(SYM, {}).get("M5") or []) if b["time"] + 300 <= now]
        if b5: tail = (np.array([b["time"] for b in b5], np.int64), np.array([[b["open"], b["high"], b["low"], b["close"]] for b in b5]))
    except Exception as exc:
        log(dict(kind="TAIL_BARS_UNAVAILABLE", acct=ACCT, error=type(exc).__name__ + ":" + str(exc)[:120]))
    m5 = load_m5(tail); x = h4_state(m5); sigs = signals_all(m5, x)
    log(dict(kind="STATE", acct=ACCT, **state_summary(m5, x)))
    try:
        process_account(ACCT, sigs, m5, now, dry, replay)
    except Exception as exc:                                # fail closed
        log(dict(kind="ACCOUNT_ERROR", acct=ACCT, error=type(exc).__name__ + ":" + str(exc)[:200])); return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
