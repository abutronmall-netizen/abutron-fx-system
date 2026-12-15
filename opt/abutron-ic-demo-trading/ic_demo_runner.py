#!/usr/bin/env python3
"""ABUTRON IC Markets DEMO runner: FP DEMO 0512's MACROSS_M1 book (p48/p52 config) on IC DEMO ••••9310.

Authorised by David 3 Dec 2026 20:16 SAST ("after that load the 0512 to ic markets", "and enable trading"):
DEMO order routing on this ONE IC Markets DEMO connection only. Nothing live.

Per pass (systemd timer, ~30 s):
  1. CRM (SQLite, read-only): the pinned connection must be IC Markets / DEMO / ICMarketsSC-Demo / CONNECTED /
     owner approved. The portal switch (apex_trade_controls.desired_enabled for this connection) is the ON/OFF.
  2. IC terminal files (written by AbutronICDemoTraderV1 inside the IC client terminal): account/positions/deals/specs
     and closed bars. Hard guard: EA guard OK, server == ICMarketsSC-Demo, trade mode DEMO, fresh.
  3. The unchanged 0512 MACROSS code (abutron.agent.macross from the p52 0512 tree, read-only) builds candidates
     from an IC feed snapshot (same JSON shape as the FP feed). Same env parameters as 0512 with IC symbol names.
  4. 0512's guards: p52 22:00-07:00 SAST entry pause, the entry-quality account guards via the unchanged
     entry_quality_gate.evaluate (max 3 open incl. in-flight, 18/day, 2 % daily loss cap, 2-loss -> 4 h pause,
     CORE group cap) with the MACROSS drop set, plus the p48 HTF veto (ABUTRON_MACROSS_HTF_VETO=1).
  5. Sizing exactly like 0512: fixed lot map, refused when above min(0.5 % MACROSS risk, 0.5 % runner cap,
     0.60 % EA cap) of IC equity at the planned stop (macross.apply_lot_mode).
  6. Only when the portal switch is ON (and no kill file): a request file for the EA, which re-checks everything.
Switch OFF = full decision path is still evaluated and logged, nothing is sent (SWITCH_OFF_NOT_SENT).
Never writes the CRM. Never closes or modifies positions (broker-side SL/TP only).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import sys
import time
import uuid
from pathlib import Path

SERVER = "ICMarketsSC-Demo"
BROKER = "IC Markets"
CRM_DB = "/var/lib/apex-signup/accounts.sqlite3"
CID = os.environ.get("ABUTRON_IC_CID", "")
ROOT = Path(os.environ.get("ABUTRON_DATA_ROOT", "/var/lib/abutron-ic-demo-9310"))
TERM = Path("/var/lib/private/abutron-client-mt5-%s" % CID)
FILES = TERM / "terminal/MQL5/Files"
SYMS = ("XAUUSD", "DE40")                       # IC broker symbols the MACROSS book needs (required)
MX_CORE = {"XAUUSD.r": "XAUUSD", "DE40": "DE40"}  # MACROSS symbol (0512 name for gold) -> IC broker symbol
# allsym (David 4 Dec 2026 t299u): the other Research OS symbols on IC (EA v1.02 allow list). Optional: used only when the EA
# exports a live spec (bid/ask > 0, volume_min > 0) and bars for them; missing ones are skipped, never a refusal.
MX_EXTRA = {s_: s_ for s_ in ("EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USTEC", "US30", "US500", "XTIUSD", "USDCHF", "NZDUSD",
                              "BTCUSD")}
MX = dict(MX_CORE, **MX_EXTRA)
BACK = {v: k for k, v in MX.items()}
ACCOUNT_MAX_AGE_S = 30
BARS_MAX_AGE_S = 45
REQ_TTL_S = 45
ACK_WAIT_S = 20
IC_EA_MAX_LOT = {"XAUUSD": 0.10, "DE40": 2.0, "EURUSD": 0.50, "GBPUSD": 0.50, "USDJPY": 0.50, "AUDUSD": 0.50,
                 "USTEC": 2.0, "US30": 2.0, "US500": 5.0, "XTIUSD": 1.0, "USDCHF": 0.50, "NZDUSD": 0.50,
                 "BTCUSD": 0.10}   # AbutronICDemoTraderV1 v1.02 TMAXLOT (EA re-checks)
PERIOD = {"M1": 60, "M5": 300, "M15": 900, "H1": 3600, "H4": 14400, "D1": 86400}


class Refuse(Exception):
    pass


def now_iso(t=None):
    return dt.datetime.fromtimestamp(time.time() if t is None else t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def jlog(name, rec):
    p = ROOT / name
    if p.exists() and p.stat().st_size > 20_000_000:
        os.replace(p, p.with_suffix(p.suffix + ".1"))
    with open(p, "a") as fh:
        fh.write(json.dumps(dict(rec, ts_utc=now_iso()), default=str) + "\n")


def write_json(p: Path, body):
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(body, indent=1, default=str, sort_keys=True))
    os.replace(tmp, p)


# ---------------------------------------------------------------- CRM (read-only)
def crm():
    if len(CID) != 32:
        raise Refuse("CID_NOT_PINNED")
    with sqlite3.connect("file:%s?mode=ro" % CRM_DB, uri=True, timeout=5) as db:
        db.execute("PRAGMA query_only=ON")
        row = db.execute("""SELECT c.broker,c.environment,c.broker_server,c.status,c.account_reference,
                                   c.worker_binding,a.status FROM apex_mt5_connections c
                            JOIN accounts a ON a.id=c.account_id WHERE c.id=?""", (CID,)).fetchone()
        sw = db.execute("SELECT desired_enabled,effective_enabled,last_error FROM apex_trade_controls WHERE connection_id=?",
                        (CID,)).fetchone()
    if row is None:
        raise Refuse("CRM_CONNECTION_MISSING")
    broker, env, server, status, ref, binding, owner = row
    if broker != BROKER or env != "DEMO" or server != SERVER:
        raise Refuse("CRM_NOT_IC_DEMO")          # hard guard: never anything but IC DEMO
    if status != "CONNECTED" or not binding or owner != "approved":
        raise Refuse("CRM_NOT_CONNECTED:" + str(status))
    return str(ref), {"desired_enabled": (sw[0] if sw else None), "effective_enabled": (sw[1] if sw else None),
                      "last_error": (sw[2] if sw else None)}


# ---------------------------------------------------------------- IC terminal files
def _lines(p: Path, schema: str, max_age: float):
    try:
        text = p.read_text(encoding="utf-8", errors="strict")
    except FileNotFoundError:
        raise Refuse(schema + "_MISSING")
    ln = text.splitlines()
    if len(ln) < 5 or ln[0] != schema or ln[1] != CID or not ln[-1].startswith("END\t"):
        raise Refuse(schema + "_HEADER")
    if int(ln[-1].split("\t")[1]) != len(ln) - 5:
        raise Refuse(schema + "_COUNT")
    gmt, off = int(ln[2]), int(ln[3])
    age = time.time() - gmt
    if not -5 <= age <= max_age:
        raise Refuse(schema + "_STALE:%d" % age)
    off = int(round(off / 1800.0)) * 1800      # broker server offset (IC: UTC+2/+3)
    return gmt, off, [x.split("\t") for x in ln[4:-1]]


def read_account():
    gmt, off, rows = _lines(FILES / "ABXIC_TRADE_ACCOUNT_V1.txt", "ABXIC_TRADE_ACCOUNT_V1", ACCOUNT_MAX_AGE_S)
    kv = {r[0]: r[1] for r in rows if len(r) == 2}
    if kv.get("GUARD") != "OK":
        raise Refuse("EA_GUARD_" + str(kv.get("GUARD")))
    if kv.get("SERVER") != SERVER or kv.get("TRADE_MODE") != "DEMO":
        raise Refuse("ACCOUNT_NOT_IC_DEMO")       # hard guard (python side; the EA checks again per order)
    magic = int(kv["MAGIC"])
    pos, deals, specs, prisk = [], [], {}, {}
    for r in rows:
        if r[0] == "PRISK" and len(r) == 4:
            prisk[str(r[1])] = (float(r[2]), r[3] == "1")
        if r[0] == "POS" and len(r) == 12:
            pos.append(dict(ticket=int(r[1]), sym=r[2], side=("BUY" if r[3] == "0" else "SELL"), volume=float(r[4]),
                            price=float(r[5]), sl=float(r[6]), tp=float(r[7]), profit=float(r[8]), magic=int(r[9]),
                            t=int(r[10]), pos=str(r[11])))
        elif r[0] == "DEAL" and len(r) == 15:
            deals.append(dict(ticket=int(r[1]), t=int(r[2]), sym=r[3], type=int(r[4]), entry=int(r[5]),
                              volume=float(r[6]), price=float(r[7]),
                              net=float(r[8]) + float(r[9]) + float(r[10]) + float(r[11]),
                              magic=int(r[12]), pos=str(r[13]), order=int(r[14])))
        elif r[0] == "SPEC" and len(r) == 18:
            s = r[1]
            specs[s] = dict(symbol=s, digits=int(r[2]), point=float(r[3]), tick_size=float(r[4]),
                            tick_value_loss=float(r[5]), tick_value_profit=float(r[6]), volume_min=float(r[7]),
                            volume_max=float(r[8]), volume_step=float(r[9]), stops_level=int(r[10]),
                            freeze_level=int(r[11]), bid=float(r[12]), ask=float(r[13]), tick_time_server=int(r[14]),
                            contract_size=float(r[15]), filling=int(r[16]), trade_mode=int(r[17]))
    # CN (Callisto/Nick DEMO bot, David 7 Dec 2026 t358u): positions/deals/PRISK of the magics listed in
    # ABUTRON_IC_IGNORE_MAGICS belong to a separate strategy on this account and never count toward this runner's
    # caps, owner-risk sizing or daily loss logic. Unset/empty (default, 9310) = unchanged behaviour.
    _ign = {int(x) for x in os.environ.get("ABUTRON_IC_IGNORE_MAGICS", "").replace(",", " ").split() if x.strip().isdigit()}
    # ic-guard-fix 12 Dec 2026: other allowed strategies' positions (copier / CN magics) stay out of this runner's own
    # position list, but are now tracked and their stop risk counts toward the total-open-risk checks below.
    _broker_total = len(pos)
    _other_keys = {str(p["ticket"]) for p in pos if _ign and magic not in _ign and p["magic"] in _ign}
    _other_risk = [prisk.get(k) for k in _other_keys]
    _other_proved = all(v is not None and v[1] for v in _other_risk)
    _other_usd = round(sum(v[0] for v in _other_risk if v is not None), 2)
    if _ign and magic not in _ign:
        _drop = {str(p["ticket"]) for p in pos if p["magic"] in _ign}
        pos = [p for p in pos if p["magic"] not in _ign]
        deals = [d for d in deals if d["magic"] not in _ign]
        prisk = {k: v for k, v in prisk.items() if k not in _drop}
    return dict(gmt=gmt, offset=off, balance=float(kv["BALANCE"]), equity=float(kv["EQUITY"]),
                currency=kv.get("CURRENCY"), term_trade_allowed=kv.get("TERM_TRADE_ALLOWED"),
                margin_free=(float(kv["MARGIN_FREE"]) if kv.get("MARGIN_FREE") else None),
                acct_trade_expert=kv.get("ACCT_TRADE_EXPERT"), magic=magic, positions=pos, deals=deals, specs=specs,
                prisk=prisk, broker_positions_total=_broker_total, other_positions=len(_other_keys),
                other_open_risk_usd=_other_usd, other_risk_proved=_other_proved)


def read_bars():
    gmt, off, rows = _lines(FILES / "ABXIC_TRADE_BARS_V1.txt", "ABXIC_TRADE_BARS_V1", BARS_MAX_AGE_S)
    out = {}
    for r in rows:
        if r[0] != "BAR" or len(r) != 9 or r[2] not in PERIOD:
            continue
        t = int(r[3]) - off
        o, h, l, c = map(float, r[4:8])
        if not 0 < l <= min(o, c) <= max(o, c) <= h:
            continue
        out.setdefault(r[1], {}).setdefault(r[2], {})[t] = {"time": t, "open": o, "high": h, "low": l, "close": c}
    return gmt, off, {s: {tf: [v[k] for k in sorted(v)] for tf, v in d.items()} for s, d in out.items()}


# ---------------------------------------------------------------- order ledger (requests / acks)
def ledger():
    p = ROOT / "orders.jsonl"
    rows = []
    if p.exists():
        for line in p.read_text().splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    return rows


def acks():
    out = {}
    for p in FILES.glob("ABXIC_ORDER_ACK_V1_*.txt"):
        ln = p.read_text(errors="replace").splitlines()
        if len(ln) >= 10 and ln[0] == "ABXIC_ORDER_ACK_V1":
            out[ln[1]] = dict(request_id=ln[1], status=ln[2], reason=ln[3], retcode=int(ln[4] or 0), order=int(ln[5] or 0),
                              deal=int(ln[6] or 0), price=float(ln[7] or 0), volume=float(ln[8] or 0), gmt=int(ln[9] or 0))
    return out


def reconcile():
    """Attach EA acks to the ledger (append ACK rows); return {request_id: ack} and pending (no ack yet) requests."""
    led, ak = ledger(), acks()
    seen = {r["request_id"] for r in led if r.get("kind") == "ACK"}
    pend = []
    for r in led:
        if r.get("kind") != "REQUEST":
            continue
        rid = r["request_id"]
        if rid in ak and rid not in seen:
            jlog("orders.jsonl", dict(ak[rid], kind="ACK", candidate_id=r.get("candidate_id"), symbol=r.get("symbol"),
                                      side=r.get("side")))
            seen.add(rid)
            try:
                _mo3_release_late(r.get("candidate_id"), ak[rid])
            except Exception:  # noqa: BLE001 - never break reconcile
                pass
        elif rid not in ak and rid not in seen:
            if time.time() - float(r.get("t", 0)) < REQ_TTL_S + 30:
                pend.append(r)
    return ak, pend


def entry_status_factory(acct):
    led = ledger()
    by_cand = {}
    for r in led:
        if r.get("kind") == "REQUEST":
            by_cand.setdefault(r.get("candidate_id"), {})["req"] = r
        elif r.get("kind") == "ACK":
            by_cand.setdefault(r.get("candidate_id"), {})["ack"] = r

    def status(entry):
        cid_ = entry.get("candidate_id")
        out = {"candidate_id": cid_, "state": "UNKNOWN"}
        x = by_cand.get(cid_) or {}
        ack = x.get("ack")
        if not ack:
            out["state"] = "UNFILLED" if time.time() - float(entry.get("t") or 0) > 600 else "UNKNOWN"
            return out
        if ack.get("status") != "FILLED" or not ack.get("order"):
            out["state"] = "UNFILLED"
            return out
        posid = str(ack["order"])
        fill = float(ack.get("price") or entry.get("price") or 0)
        p = next((p for p in acct["positions"] if p["pos"] == posid), None)
        stop = (p["sl"] if p and p["sl"] > 0 else float(entry.get("stop") or 0)) or None
        out.update(fill=fill, stop=stop, stop_dist=(abs(fill - stop) if stop else None), volume=ack.get("volume"))
        if p:
            out["state"] = "OPEN"
            return out
        closed = [d for d in acct["deals"] if d["pos"] == posid and d["entry"] in (1, 3)]
        if closed and sum(d["volume"] for d in closed) + 1e-9 >= float(ack.get("volume") or 0):
            out.update(state="CLOSED", pnl=round(sum(d["net"] for d in acct["deals"] if d["pos"] == posid), 2))
        else:
            out["state"] = "UNKNOWN"   # fail closed (blocks adds)
        return out
    return status


class _GoldPlanned(Exception):
    pass


# ---------------------------------------------------------------- demo equity sizer (David t318u/t319u 5 Dec 2026)
# ABUTRON_SIZER=1 (DEMO drop-in; unset/0 = previous sizing, the kill switch): lots = live equity x ABUTRON_SIZER_RISK_PCT
# (default 2) / loss per lot at the stop, floored to step, clamped to broker/EA max; below the broker min lot -> min lot
# only while its stop risk <= ABUTRON_SIZER_MINLOT_MAX_PCT (default 7, 9310's BTC level), else HOLD SIZING_SIZER_MINLOT_*.
_SIZER_PATH = "/opt/abutron-demo-sizer-20261205T171645Z"


def _sizer_on():
    return os.environ.get("ABUTRON_SIZER", "0").strip() == "1"


def _sizer_risk_pct():
    v = float(os.environ.get("ABUTRON_SIZER_RISK_PCT", "2.0") or 2.0)
    if not 0 < v <= 5.0:
        raise ValueError("SIZER_RISK_PCT_INVALID")
    return v


def _sizer_minlot_max():
    v = float(os.environ.get("ABUTRON_SIZER_MINLOT_MAX_PCT", "7.0") or 7.0)
    if not 0 <= v <= 10.0:  # 9839 min-lot cap raised to 10 (David 10 Dec 2026 18:12 SAST)
        raise ValueError("SIZER_MINLOT_MAX_PCT_INVALID")
    return v




# ---- MIN-LOT FLOOR (David Walker 11 Dec 2026 04:32 SAST: "he trades 0.01 on EUR40"). ABUTRON_MINLOT_FLOOR=1 (unset/0 = off):
# when the risk-% lot rounds below the broker minimum, trade the minimum lot anyway (stop loss always on the order) provided
# (a) the min-lot margin (MPL x min lot, from the copier EA's ABXVP_STATE_V1 MPL row) <= 50 % of free margin, (b) its stop risk
# <= ABUTRON_MINLOT_FLOOR_MAX_RISK_PCT (default and hard max 100 % = a stop can never lose more than the account).
# Open-risk guard: a floor trade may bypass the owner open-risk cap only as the FIRST open position of this runner; further
# entries are blocked while any open position's stop risk > 20 % of equity. Logged with its real % risk (floor_trades.jsonl).
def _floor_on():
    return os.environ.get("ABUTRON_MINLOT_FLOOR", "0").strip() == "1"


def _ic_mpl(bsym):
    try:
        p = FILES / "ABXVP_STATE_V1.txt"
        if time.time() - p.stat().st_mtime > 120:
            return None
        for ln in p.read_text(errors="replace").splitlines():
            r = ln.split("\t")
            if len(r) == 3 and r[0] == "MPL" and r[1] == bsym:
                return float(r[2])
    except (OSError, ValueError):
        return None
    return None


def _minlot_floor(acct, bsym, loss_per_lot, vmin, vmax, why):
    eq = float(acct["equity"])
    if not vmin <= vmax + 1e-12:
        raise ValueError("FLOOR_MINLOT_ABOVE_MAX_LOT")
    risk = vmin * float(loss_per_lot)
    pct = risk * 100.0 / eq
    cap = min(float(os.environ.get("ABUTRON_MINLOT_FLOOR_MAX_RISK_PCT", "100") or 100), 100.0)
    if pct > cap + 1e-9:
        raise ValueError("FLOOR_MINLOT_RISK_%.0fPCT_ABOVE_%gPCT" % (pct, cap))
    mpl = _ic_mpl(bsym)
    if not mpl or mpl <= 0:
        raise ValueError("FLOOR_MARGIN_UNKNOWN")
    need, free = mpl * vmin, acct.get("margin_free")
    if free is None or need > float(free) * 0.5 + 1e-9:
        raise ValueError("FLOOR_MARGIN_%.2f_ABOVE_50PCT_OF_FREE_%s" % (need, free))
    return {"volume": float(vmin), "risk_usd": round(risk, 2), "risk_pct": round(pct, 3), "target_pct": _sizer_risk_pct(),
            "equity": round(eq, 2), "loss_per_lot": round(float(loss_per_lot), 4), "minlot_used": True, "minlot_floor": True,
            "floor_reason": why, "margin_needed": round(need, 2), "margin_free": free, "sizer": "minlot_floor_v1"}


# ---- EQUITY LADDER (David Walker 11 Dec 2026 05:31 SAST, pt629u). ABUTRON_LOT_LADDER=1 (unset/0 = previous sizing, the kill switch):
# lot = equity step band lot (<200 0.01, 200-999 0.02, 1000-4999 0.03, 5000-9999 0.05, >=10000 0.10; one order) (/opt/abutron-lot-ladder/lot_ladder.py), clamped to broker/EA max (the compiled IC EA still rejects XAUUSD > 0.10 = IC_EA_MAX_LOT).
# Guards: SL on the order; stop risk <= 100 % of equity; margin (MPL x lot) <= 50 % of free margin; TOTAL open stop risk (open positions + this pass) + new <= 100 % of equity
# (replaces the 20 % owner-risk rule for this runner). Every ladder trade is logged with its real % risk (ladder_trades.jsonl).
def _ladder_on():
    return os.environ.get("ABUTRON_LOT_LADDER", "0").strip() == "1"


def _ladder_mod():
    if "/opt/abutron-lot-ladder" not in sys.path:
        sys.path.insert(0, "/opt/abutron-lot-ladder")
    try:
        import lot_ladder
        return lot_ladder
    except ImportError:
        raise ValueError("LADDER_MODULE_UNAVAILABLE")


def _demo_sizer():
    try:
        if _SIZER_PATH not in sys.path:
            sys.path.insert(0, _SIZER_PATH)
        import demo_sizer
        return demo_sizer
    except ImportError:
        raise ValueError("SIZER_MODULE_UNAVAILABLE")


def ic_gold_fixed_lot():
    """IC gold override (David 3 Dec 2026 22:46 SAST "for gold do 0.01"): ABUTRON_IC_GOLD_FIXED_LOT=0.01 sizes XAUUSD at a
    fixed 0.01 lot, bypassing the 0.5 % per-trade cap, under a hard stop-risk ceiling ABUTRON_IC_GOLD_MAX_RISK_PCT
    (default 10 % of equity). Unset = unchanged (0512 sizing). Never above 0.01."""
    v = os.environ.get("ABUTRON_IC_GOLD_FIXED_LOT", "").strip()
    if not v:
        return None
    lot = float(v)
    if not 0 < lot <= 0.01:
        raise ValueError("IC_GOLD_FIXED_LOT_OUT_OF_RANGE")
    return lot


def ic_gold_plan(cand, sp, equity):
    from decimal import Decimal as D, ROUND_FLOOR
    loss_per_lot = abs(float(cand["price"]) - float(cand["stop_loss"])) / sp["tick_size"] * sp["tick_value_loss"]
    if not loss_per_lot > 0:
        raise ValueError("LOSS_PER_LOT_INVALID")
    step = D(str(sp["volume_step"]))
    lot = (D(str(ic_gold_fixed_lot())) / step).to_integral_value(rounding=ROUND_FLOOR) * step
    if lot <= 0 or lot < D(str(sp["volume_min"])):
        raise ValueError("IC_GOLD_FIXED_LOT_BELOW_BROKER_MIN")
    risk = float(lot) * loss_per_lot
    ceiling = float(os.environ.get("ABUTRON_IC_GOLD_MAX_RISK_PCT", "10") or 10) / 100.0
    if not (equity > 0 and risk <= equity * min(ceiling, 0.10)):
        raise ValueError("IC_GOLD_001_STOP_RISK_ABOVE_%g_PCT:%.2f_USD" % (min(ceiling, 0.10) * 100, risk))
    return {"volume": float(lot), "estimated_stop_risk_usd": round(risk, 2), "macross_lot_mode": "ic_gold_fixed_0.01",
            "stop_risk_pct_of_equity": round(risk * 100.0 / equity, 2)}


def send_request(cand, plan, login, uid, gid):
    # auto-lot 2% (David 3 Dec 2026 23:09 SAST): hard ceilings at send time. Gold min-lot fallback stays <= 0.01;
    # every other order <= the EA's own per-symbol max lot (XAUUSD 0.10, DE40 2.0).
    if MX[cand["symbol"]] == "XAUUSD" and plan.get("macross_lot_mode") == "ic_gold_fixed_0.01" and float(plan["volume"]) > 0.01 + 1e-9:
        raise ValueError("IC_GOLD_VOLUME_ABOVE_0.01")
    if float(plan["volume"]) > IC_EA_MAX_LOT.get(MX[cand["symbol"]], 0.0) + 1e-9:
        raise ValueError("IC_VOLUME_ABOVE_EA_MAX_LOT")
    rid = uuid.uuid4().hex
    body = "\r\n".join(["ABXIC_ORDER_REQ_V1", rid, CID, login, SERVER, MX[cand["symbol"]], cand["direction"],
                        "%.2f" % plan["volume"], repr(float(cand["stop_loss"])), repr(float(cand["take_profit"])),
                        str(int(time.time()) + REQ_TTL_S), "END"]) + "\r\n"
    tmp = FILES / ("ABXIC_ORDER_TMP_" + rid + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(body)
        fh.flush()
        os.fsync(fh.fileno())
    os.chown(tmp, uid, gid)
    os.replace(tmp, FILES / ("ABXIC_ORDER_REQ_V1_" + rid + ".txt"))
    rec = dict(kind="REQUEST", request_id=rid, candidate_id=cand["candidate_id"], symbol=cand["symbol"],
               broker_symbol=MX[cand["symbol"]],
               side=cand["direction"], volume=plan["volume"], price=cand["price"], stop_loss=cand["stop_loss"],
               take_profit=cand["take_profit"], est_stop_risk_usd=plan.get("estimated_stop_risk_usd"),
               entry_trigger=cand.get("macross_entry_trigger"), leg_key=cand.get("macross_leg_key"), t=time.time(),
               source=cand.get("source", "macross"), ros_plan_id=cand.get("ros_plan_id"),
               rc_strategy_id=cand.get("rc_strategy_id"))
    jlog("orders.jsonl", rec)
    deadline = time.time() + ACK_WAIT_S
    while time.time() < deadline:
        time.sleep(1.0)
        a = FILES / ("ABXIC_ORDER_ACK_V1_" + rid + ".txt")
        if a.exists():
            return rid, acks().get(rid)
    return rid, None


# ---------------------------------------------------------------- gold hard trend guard (David 4 Dec 2026, "fix it now")
# ABUTRON_IC_GOLD_TREND_HARD=1 (IC drop-ins only, default off): for XAUUSD.r new entries on EVERY path (cross, SMC, INST)
#  1. TREND_MISALIGNED (entry_quality_gate m15/h1 trend state) becomes blocking -> TREND_MISALIGNED_BLOCK
#  2. fast price-vs-H1: SELL blocked when price (entry price or last closed M5 close) > closed-H1 EMA34, BUY when <;
#     SELL blocked when the last closed H1 close > EMA10, BUY when <. Fail closed with < 40 closed H1 bars.
def _ema_last(x, n):
    a = 2.0 / (n + 1.0); e = None
    for v in x:
        e = v if e is None else a * v + (1.0 - a) * e
    return e


def gold_trend_check(side, price, m5, h1):
    c = [b[4] for b in (h1 or [])]
    if len(c) < 40:
        return {"blocks": ["H1_DATA_MISSING_GOLD_TREND"], "detail": {"h1_bars": len(c)}}
    e10, e34 = _ema_last(c, 10), _ema_last(c, 34)
    m5c = m5[-1][4] if m5 else None
    px = [float(price)] + ([float(m5c)] if m5c is not None else [])
    d = {"ema10": round(e10, 3), "ema34": round(e34, 3), "h1_last_close": c[-1], "price": float(price), "m5_last_close": m5c}
    out = []
    if side == "SELL":
        if max(px) > e34: out.append("H1_PRICE_ABOVE_EMA34_SELL")
        if c[-1] > e10: out.append("H1_CLOSE_ABOVE_EMA10_SELL")
    elif side == "BUY":
        if min(px) < e34: out.append("H1_PRICE_BELOW_EMA34_BUY")
        if c[-1] < e10: out.append("H1_CLOSE_BELOW_EMA10_BUY")
    return {"blocks": out, "detail": d}


# ---------------------------------------------------------------- Research OS entry source (David 4 Dec 2026 ~18:35 SAST, t298u)
# ABUTRON_IC_ENTRY_SOURCE=research_os (IC DEMO drop-in only; default/unset = MACROSS, unchanged): new entries come from the
# latest Research OS plan (read-only research-os.json) instead of MACROSS. Same order path, sizing (2 % auto + gold 0.01
# min-lot fallback <= 10 %), news filter, gold hard trend, H1 agree, entry-quality gate, daily cap, max/day, 22:00-07:00 pause.
# Only fresh (<= ABUTRON_ROS_MAX_AGE_S) status=PLAN BUY/SELL plans with confidence >= ABUTRON_ROS_MIN_CONF; market entry only
# while price is inside the plan entry zone (+/- ABUTRON_ROS_ZONE_TOL_R x stop distance); plan stop and 3R target;
# once per Research OS episode+side per account (state: <ROOT>/research_os_state.json). Never closes/modifies positions.
ROS_JSON = Path(os.environ.get("ABUTRON_ROS_PLANS", "/var/lib/abutron-research-os/research-os.json"))
ROS_MAP = {"XAUUSD": "XAUUSD.r", "GER40": "DE40", "US100": "USTEC", "EURUSD": "EURUSD", "GBPUSD": "GBPUSD",
           "USDJPY": "USDJPY", "AUDUSD": "AUDUSD", "US30": "US30", "US500": "US500", "XTIUSD": "XTIUSD",
           "USDCHF": "USDCHF", "NZDUSD": "NZDUSD", "BTCUSD": "BTCUSD"}   # Research OS canonical -> runner symbol


# ---------------------------------------------------------------- Research OS no-filters (David 4 Dec 2026 20:40 SAST, t305u)
# ABUTRON_ROS_NO_FILTERS=1 (IC DEMO drop-in only; unset = unchanged): "remove all filters i only want research os to handle
# research and placing trades". For research_os candidates only: no min confidence (any fresh PLAN BUY/SELL), no H1 agree,
# no SAST entry pause, no news filter, no ML gate, no entry-quality gate (daily cap/max open/trades-day/no-stacking/two
# strikes/loss pause/trend), no gold hard trend, and min lot (no % ceiling) when 2 % sizing rounds below the broker min.
# KEPT: plan freshness, once per plan (acted), entry zone, stop/target sanity, plan stop + target, 2 % sizing, EA max lot,
# USDJPY/USDCHF off (ABUTRON_ROS_SYMBOLS), CRM portal switch, kill file, EA guards (EA MAX_OPEN 3).
# ABUTRON_IC_DRY_RUN=1: full path evaluated, WOULD_SEND logged, nothing sent, nothing marked acted.
def ros_nofilters():
    return os.environ.get("ABUTRON_ROS_NO_FILTERS", "0").strip() == "1"


def entry_source():
    return os.environ.get("ABUTRON_IC_ENTRY_SOURCE", "macross").strip().lower() or "macross"


def _ros_state():
    p = ROOT / "research_os_state.json"
    try:
        st = json.loads(p.read_text())
    except (FileNotFoundError, ValueError):
        st = {}
    st.setdefault("acted", {}); st.setdefault("logged", {})
    return st


def _ros_save(st):
    if len(st["logged"]) > 500:
        st["logged"] = dict(list(st["logged"].items())[-300:])
    if len(st["acted"]) > 2000:
        st["acted"] = dict(list(st["acted"].items())[-1000:])
    write_json(ROOT / "research_os_state.json", st)


def _mark(mx, cand, outcome):
    if cand.get("source") != "research_os":
        return mx.mark_signal(cand, outcome)
    if outcome == "RESERVED":
        st = _ros_state()
        st["acted"][cand["ros_key"]] = {"t": now_iso(), "plan_id": cand.get("ros_plan_id"), "candidate_id": cand["candidate_id"]}
        _ros_save(st)


# --- AF-102 (David 6 Dec 2026 13:44 SAST, DEMO only): an EA MAX_OPEN_3 rejection no longer burns the Research OS /
# research-cycle signal. The 'acted' mark is removed so a LATER scan in the same move can retry once a slot frees.
# Anti-storm: after a MAX_OPEN_3 reject the key waits for a new scan AND >= ABUTRON_IC_MAXOPEN_RETRY_MIN_S (default 600 s),
# so at most one send per scan. A FILLED order keeps the normal 'acted' dedupe. EA MAX_OPEN 3 itself is unchanged.
# KILL SWITCH: ABUTRON_IC_MAXOPEN_RETRY=0 (previous behaviour: any send marks the signal acted for good).
def _mo3_on():
    return os.environ.get("ABUTRON_IC_MAXOPEN_RETRY", "1").strip() != "0"


def _mo3_is_reject(ack):
    return bool(ack) and ack.get("status") == "REJECTED" and ack.get("reason") == "MAX_OPEN_3"


def _mo3_release(key, scan, request_id):
    st = _ros_state()
    if key not in st["acted"]:
        return False
    st["acted"].pop(key, None)
    st.setdefault("mo3", {})[key] = {"scan": scan, "t": time.time(), "at": now_iso(), "request_id": request_id}
    if len(st["mo3"]) > 200:
        st["mo3"] = dict(list(st["mo3"].items())[-100:])
    _ros_save(st)
    return True


def _mo3_wait(st, key, gen):
    if not _mo3_on():
        return False
    x = (st.get("mo3") or {}).get(key)
    if not x:
        return False
    try:
        min_s = float(os.environ.get("ABUTRON_IC_MAXOPEN_RETRY_MIN_S", "600") or 600)
    except ValueError:
        min_s = 600.0
    return x.get("scan") == gen or (time.time() - float(x.get("t") or 0)) < min_s


def _mo3_release_late(candidate_id, ack):
    """Late EA ack (arrived after send_request returned): release by candidate id."""
    if not (_mo3_on() and candidate_id and _mo3_is_reject(ack)):
        return
    st = _ros_state()
    k = next((k for k, v in st["acted"].items() if v.get("candidate_id") == candidate_id), None)
    if k:
        try:
            gen = json.loads(ROS_JSON.read_text()).get("generated_at")
        except (OSError, ValueError):
            gen = None
        _mo3_release(k, gen, ack.get("request_id"))


def _dlog(rec):
    """decisions.jsonl; Research OS HOLDs are logged once per plan and reason (the runner re-checks every 30 s)."""
    if rec.get("source") == "research_os" and rec.get("decision") == "HOLD":
        st = _ros_state()
        k = "%s|%s" % (rec.get("symbol"), (rec.get("research_os") or {}).get("ros_plan_id") or rec.get("ros_plan_id"))
        if st["logged"].get(k) == rec.get("reason"):
            return
        st["logged"][k] = rec.get("reason")
        _ros_save(st)
    jlog("decisions.jsonl", rec)


def _h1_bias_side(h1_closes):
    if len(h1_closes) < 40:
        return None
    f, s = _ema_last(h1_closes, 10), _ema_last(h1_closes, 34)
    return "BUY" if f > s else ("SELL" if f < s else None)


def _ros_episodes(gen):
    """symbol -> {plan_id, episode_id} for the IC plans of scan `gen` (tail of the newest Research OS ledger, read-only)."""
    out = {}
    try:
        led = sorted((ROS_JSON.parent / "ledger").glob("plans-*.jsonl"))
        if not led:
            return out
        with open(led[-1], "rb") as fh:
            fh.seek(0, 2); n = fh.tell(); fh.seek(max(0, n - 131072))
            tail = fh.read().decode("utf-8", "replace").splitlines()[1:]
        for line in tail:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("broker") == "ic_markets" and r.get("scan_at") == gen:
                out[r.get("symbol")] = {"plan_id": r.get("plan_id"), "episode_id": r.get("episode_id")}
    except OSError:
        pass
    return out


def available_symbols(acct, bars):
    out = set()
    for b in MX.values():
        sp = acct["specs"].get(b)
        if sp and sp["bid"] > 0 and sp["ask"] > 0 and sp["volume_min"] > 0 and sp["tick_size"] > 0 \
                and sp["tick_value_loss"] > 0 and sp["trade_mode"] != 0 and (bars.get(b) or {}).get("H1"):
            out.add(b)
    return out


# ---------------------------------------------------------------- Research Cycle strategy plans (David 4 Dec 2026 23:49 SAST)
# ABUTRON_RC_PLANS=1 (DEMO drop-in only; unset = unchanged): also take plans published by the nightly research cycle
# (/var/lib/abutron-research-cycle/strategy-plans.json, source research_cycle:<strategy_id>). The confidence floor is
# EXEMPTED only for those plans, and only while the strategy is status in_demo in promoted.json (re-read at entry time;
# demoted/missing -> skipped). Everything else is the normal Research OS path: freshness, once per plan, entry zone,
# excluded symbols, sizing, guards, EA limits. Orders/journal carry ros_plan_id = rc:<strategy_id>|... and rc_strategy_id.
RC_PLANS_JSON = os.environ.get("ABUTRON_RC_PLANS_FILE", "/var/lib/abutron-research-cycle/strategy-plans.json")
RC_PROMOTED_JSON = os.environ.get("ABUTRON_RC_PROMOTED_FILE", "/var/lib/abutron-research-cycle/promoted.json")


def rc_enabled():
    return os.environ.get("ABUTRON_RC_PLANS", "0").strip() == "1"


# rc fixes (David t607u 11 Dec 2026 02:07 SAST, IC 9839 DEMO only): ABUTRON_RC_FIX_H4_IDS = strategy ids whose plans are skipped
# when against the closed-H4 EMA200 trend published by lineup_signals.py (rc-h4-trend-XAUUSD.json). Unset = unchanged.
# Missing/stale (> 30 min) trend file -> plan skipped (fail closed).
def _rc_fix_h4(p):
    try:
        h = json.loads(open(os.environ.get("ABUTRON_RC_H4_TREND_FILE", "/var/lib/abutron-research-cycle/rc-h4-trend-XAUUSD.json")).read())
    except (OSError, ValueError):
        return "RC_FIX_H4_TREND_UNKNOWN"
    if time.time() - float(h.get("t") or 0) > 1800:
        return "RC_FIX_H4_TREND_STALE"
    s = 1 if str(p.get("direction", "")).upper() == "BUY" else -1
    return "RC_FIX_AGAINST_H4_TREND" if int(h.get("trend") or 0) * s < 0 else None


def _rc_plans_one(path, broker_key, max_age):
    """[(canonical_symbol, plan, strategy_id, reason_or_None)] for broker_key; reason set when the plan must be skipped."""
    out = []
    try:
        d = json.loads(open(path).read())
    except (OSError, ValueError):
        return out
    try:
        prom = json.loads(open(RC_PROMOTED_JSON).read())
        in_demo = {s.get("id") for s in prom.get("strategies") or [] if s.get("status") == "in_demo"}
    except (OSError, ValueError):
        in_demo = set()
    # lineup allowlist (David 11 Dec 2026 00:54 SAST, IC 9839 DEMO only): unset = unchanged. Only these strategy ids may feed this runner.
    _allow = {x.strip() for x in os.environ.get("ABUTRON_RC_ALLOW_IDS", "").split(",") if x.strip()}
    if _allow:
        in_demo = {x for x in in_demo if x in _allow}
    _fix_h4 = {x.strip() for x in os.environ.get("ABUTRON_RC_FIX_H4_IDS", "").split(",") if x.strip()}
    try:
        age = time.time() - dt.datetime.strptime(d.get("generated_at"), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc).timestamp()
    except (TypeError, ValueError):
        age = 1e9
    b = next((x for x in d.get("brokers") or [] if x.get("broker") == broker_key), None)
    for s in (b or {}).get("symbols") or []:
        p = s.get("plan") or {}
        sid = p.get("strategy_id") or ""
        reason = None
        if not str(p.get("source", "")).startswith("research_cycle:") or not sid:
            reason = "RC_NOT_A_RESEARCH_CYCLE_PLAN"
        elif sid not in in_demo:
            reason = "RC_STRATEGY_NOT_IN_DEMO"
        elif age > max_age or age < -60:
            reason = "RC_PLAN_STALE_%ds" % age
        elif sid in _fix_h4:
            reason = _rc_fix_h4(p)
        out.append((s.get("symbol"), dict(p, _rc_gen=d.get("generated_at")), sid, reason))
    return out



# ros-mtf (David t591u 10 Dec 2026 23:46 SAST, DEMO only): ABUTRON_RC_PLANS_EXTRA = comma list of extra research-cycle plan
# files (e.g. the MTF H4/H1/M15 writer's strategy-plans-mtf.json), read with exactly the same checks as the main file
# (in_demo in promoted.json, freshness, once per episode). Unset = previous behaviour (main file only).
def rc_plans(broker_key, max_age):
    out = _rc_plans_one(RC_PLANS_JSON, broker_key, max_age)
    for extra in [x.strip() for x in os.environ.get("ABUTRON_RC_PLANS_EXTRA", "").split(",") if x.strip()]:
        out += _rc_plans_one(extra, broker_key, max_age)
    return out


# ---------------------------------------------------------------- BTC wide-stop band (David 5 Dec 2026 15:54 SAST, DEMO only)
# BTC only (BTCUSD and aliases): stop distance clamped to [ABUTRON_ROS_BTC_MIN_ATR_H1 (1.5), ABUTRON_ROS_BTC_MAX_ATR_H1 (3.0)] x
# plan H1 ATR; the plan's swing stop is kept when it already lies in that band. Stop and 3R target are anchored on the price the
# order is sent at (current bid/ask), not the plan entry. Quote guard: BTC skipped when the last tick is older than
# ABUTRON_ROS_BTC_MAX_TICK_AGE_S (180 s) or the plan was built on a stale/frozen quote or bars.
# Kill switch: ABUTRON_ROS_BTC_BAND=0 (unset/1 = on).
def _btc_on():
    import os as _o
    return _o.environ.get("ABUTRON_ROS_BTC_BAND", "1").strip() != "0"


def _is_btc_sym(*names):
    return any(str(n or "").upper().startswith(("BTC", "XBT")) for n in names)


def _btc_plan_block(s, p):
    """Reason string when the plan itself was built on a stale/frozen quote or stale bars, else None."""
    fr = (s or {}).get("freshness") or {}
    rs = set((p or {}).get("reasons") or [])
    if fr.get("quote_fresh") is False or "QUOTE_STALE" in rs or "BARS_STALE" in rs:
        return "ROS_BTC_PLAN_ON_STALE_QUOTE_OR_BARS"
    return None


def _btc_freeze_age(root, bid, ask, now):
    """Seconds the (bid, ask) pair has been unchanged (state file in the runner's own data dir); updates on every call."""
    import json as _j, os as _o
    path = _o.path.join(str(root), "btc-quote-freeze.json")
    try:
        st = _j.loads(open(path).read())
    except (OSError, ValueError):
        st = {}
    if st.get("bid") != bid or st.get("ask") != ask or not st.get("since"):
        st = {"bid": bid, "ask": ask, "since": now}
        try:
            tmp = path + ".tmp"
            open(tmp, "w").write(_j.dumps(st))
            _o.replace(tmp, path)
        except OSError:
            pass
    return now - float(st["since"])


def _btc_ref_price(d, other_broker):
    """Entry price of the other broker's BTC plan when that broker's BTC quote is fresh, else None."""
    for b in (d or {}).get("brokers") or []:
        if b.get("broker") != other_broker:
            continue
        for s in b.get("symbols") or []:
            if str(s.get("symbol", "")).upper().startswith(("BTC", "XBT")):
                fr = s.get("freshness") or {}
                e = (s.get("plan") or {}).get("entry")
                if fr.get("quote_fresh") and e:
                    return float(e)
    return None


def _btc_quote_block(s, p, bid, ask, tick_age_s, root, d, other_broker, px):
    """Reason string when a BTC order must be skipped because of a stale/frozen/implausible quote, else None."""
    import os as _o, time as _t
    mx = float(_o.environ.get("ABUTRON_ROS_BTC_MAX_TICK_AGE_S", "180") or 180)
    if not (bid > 0 and ask > 0 and ask >= bid):
        return "ROS_BTC_QUOTE_INVALID"
    if tick_age_s > mx:
        return "ROS_BTC_QUOTE_STALE_%ds" % tick_age_s
    frz = _btc_freeze_age(root, bid, ask, _t.time())
    if frz > mx:
        return "ROS_BTC_QUOTE_FROZEN_%ds" % frz
    r = _btc_plan_block(s, p)
    if r:
        return r
    ref = _btc_ref_price(d, other_broker)
    lim = float(_o.environ.get("ABUTRON_ROS_BTC_MAX_DIVERGE_PCT", "1.5") or 1.5)
    if ref and abs(px - ref) / ref * 100.0 > lim:
        return "ROS_BTC_QUOTE_DIVERGES_%.1fPCT_FROM_OTHER_BROKER" % (abs(px - ref) / ref * 100.0)
    return None


def _btc_geometry(side, px, p, round_to):
    """(stop, target, info) from the order price px; raises ValueError(reason) when it cannot be built."""
    import os as _o
    ah = float(p.get("atr_h1") or 0.0)
    if not ah > 0:
        raise ValueError("ROS_BTC_ATR_H1_MISSING")
    lo_m = float(_o.environ.get("ABUTRON_ROS_BTC_MIN_ATR_H1", "1.5") or 1.5)
    hi_m = float(_o.environ.get("ABUTRON_ROS_BTC_MAX_ATR_H1", "3.0") or 3.0)
    rr = float(_o.environ.get("ABUTRON_ROS_BTC_RR", "3.0") or 3.0)
    lo, hi = lo_m * ah, hi_m * ah
    s0 = float(p["stop"])
    raw = (s0 - px) if side == "SELL" else (px - s0)     # plan stop level measured from the order price
    raw = raw if raw > 0 else 0.0
    dist = min(max(raw, lo), hi)
    stop = px + dist if side == "SELL" else px - dist
    tgt = px - rr * dist if side == "SELL" else px + rr * dist
    stop, tgt = round_to(stop), round_to(tgt)
    return stop, tgt, {"plan_stop": s0, "plan_stop_dist_from_price": round(raw, 2), "atr_h1": round(ah, 2),
                       "band": [round(lo, 2), round(hi, 2)], "dist": round(abs(stop - px), 2),
                       "dist_atr_h1": round(abs(stop - px) / ah, 3), "clamped": "min" if raw < lo else ("max" if raw > hi else "kept"),
                       "order_price": px, "rr": rr}


def _book_block(rsym):
    """AF-101 (David 5 Dec 2026 19:54 SAST): Research OS book allowlist. ABUTRON_ROS_BOOK_SYMBOLS="BTCUSD,XAUUSD"
    (Research OS symbol names). Unset/empty = all symbols. Kill switch ABUTRON_ROS_BOOK_ON=0. Research-cycle plans are not affected."""
    import os as _o
    if _o.environ.get("ABUTRON_ROS_BOOK_ON", "1").strip() == "0":
        return None
    allow = {x.strip().upper() for x in _o.environ.get("ABUTRON_ROS_BOOK_SYMBOLS", "").split(",") if x.strip()}
    if not allow or str(rsym or "").upper() in allow:
        return None
    return "ROS_NOT_IN_BOOK_ALLOWLIST"


# ---------------------------------------------------------------- ros-autolearn (David Walker 12 Dec 2026 14:18 SAST, IC DEMO 9839/9310 ONLY)
# Active only when ABUTRON_ROS_AUTOLEARN=1 (demo drop-in zz~~~~~~~~ros-autolearn.conf) AND this runner's data root is an IC demo
# root. Live runners (ros_live_runner / jm) import this module but never match -> _al() is None -> behaviour unchanged.
# Reads /var/lib/abutron-ros-autolearn/demo-config.json (written by autolearn.py after walk-forward + shadow gates).
# Bounded: min_conf clamp [0.75, 0.95]; disabled markets from a fixed list; entry filters from a fixed enum. It cannot change
# lots, the owner-risk guard, stops/targets or any other key. Missing / stale (> 6 h) / bad config -> None -> old env behaviour.
# Main-scan plans only (research-cycle plans keep their own promoted.json gates). SHADOW_RETIRED plans whose shadow_status is
# PLAN are tradeable here (David: any idea >= 75 % must place the trade), subject to the market gate + filters + all guards.
AL_DEMO_ROOTS = ("/var/lib/abutron-ic-demo-9839", "/var/lib/abutron-ic-demo-9310")
AL_CFG = "/var/lib/abutron-ros-autolearn/demo-config.json"
AL_KNOWN = ("XAUUSD", "BTCUSD", "EURUSD", "GBPUSD", "AUDUSD", "NZDUSD", "US100", "US30", "US500", "GER40", "XTIUSD")
AL_FILTERS = ("ENG_M5", "ENG_M15", "ENG_M5_AND_M15", "ENG_M5_OR_M15", "HTF_H1", "HTF_H4", "HTF_D1")
AL_STALE = {"M5": 1800, "M15": 2700, "H1": 259200, "H4": 259200, "D1": 259200}
AL_LOOK = {"M5": 3, "M15": 2}


def _al():
    if os.environ.get("ABUTRON_ROS_AUTOLEARN", "0").strip() != "1" or str(ROOT) not in AL_DEMO_ROOTS:
        return None
    try:
        c = json.loads(open(AL_CFG).read())
        if c.get("scope") != "IC_DEMO_9839_9310_ONLY":
            return None
        age = time.time() - dt.datetime.strptime(c["generated_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc).timestamp()
        if age > 6 * 3600:
            return None
        mc = min(max(float(c.get("min_conf")), 0.75), 0.95)
        dis = {str(x).upper() for x in (c.get("disabled_markets") or []) if str(x).upper() in AL_KNOWN}
        fl = [f for f in (c.get("filters") or []) if f in AL_FILTERS]
        cal = [x for x in (c.get("calibration") or []) if isinstance(x, list) and len(x) == 3]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return {"version": c.get("version"), "min_conf": mc, "disabled": dis, "filters": fl, "calibration": cal}


def _al_cal(conf, alc):
    for lo, hi, pw in alc.get("calibration") or []:
        try:
            if float(lo) <= conf < float(hi) or (conf >= 1.0 and float(hi) >= 1.0):
                return pw
        except (TypeError, ValueError):
            pass
    return None


def _al_engulf(b1, b):
    """Exact TA-Lib CDLENGULFING rule (same as autolearn.py): +1 bullish, -1 bearish, 0 none."""
    o1, c1, o, c = b1["open"], b1["close"], b["open"], b["close"]
    w, w1 = c >= o, c1 >= o1
    if w and not w1 and ((c >= o1 and o < c1) or (c > o1 and o <= c1)):
        return 1
    if not w and w1 and ((o >= c1 and c < o1) or (o > c1 and c <= o1)):
        return -1
    return 0


def _al_feats(bl, side):
    """Filter flags from CLOSED broker bars only (same definitions as autolearn.py). None = cannot evaluate -> fail closed."""
    t = time.time()
    out = {}

    def closed(tf):
        b = [x for x in (bl.get(tf) or []) if x["time"] + PERIOD[tf] <= t]
        if not b or t - (b[-1]["time"] + PERIOD[tf]) > AL_STALE[tf]:
            return None
        return b
    eng = {}
    for tf in ("M5", "M15"):
        b = closed(tf)
        if b is None or len(b) < AL_LOOK[tf] + 1:
            eng[tf] = None
            continue
        eng[tf] = any(_al_engulf(b[i - 1], b[i]) == side for i in range(len(b) - AL_LOOK[tf], len(b)))
    m5, m15 = eng["M5"], eng["M15"]
    out["ENG_M5"], out["ENG_M15"] = m5, m15
    out["ENG_M5_AND_M15"] = None if m5 is None or m15 is None else (m5 and m15)
    out["ENG_M5_OR_M15"] = None if m5 is None or m15 is None else (m5 or m15)
    for tf in ("H1", "H4", "D1"):
        b = closed(tf)
        if b is None or len(b) < 50:
            out["HTF_" + tf] = None
            continue
        sma = sum(x["close"] for x in b[-50:]) / 50.0
        out["HTF_" + tf] = side * (b[-1]["close"] - sma) > 0
    return out


def ros_candidates(acct, bars, avail=None):
    import hashlib
    min_conf = float(os.environ.get("ABUTRON_ROS_MIN_CONF", "0.60") or 0.60)
    if ros_nofilters():
        # t305u: no confidence floor unless set. t309u (David 22:55 SAST): ABUTRON_ROS_MIN_CONF still applies when set (0.85).
        min_conf = float(os.environ.get("ABUTRON_ROS_MIN_CONF", "0") or 0)
    _alc = _al()                                         # ros-autolearn (IC DEMO only; None elsewhere)
    if _alc is not None:
        min_conf = _alc["min_conf"]
    max_age = float(os.environ.get("ABUTRON_ROS_MAX_AGE_S", "1200") or 1200)
    tol_r = float(os.environ.get("ABUTRON_ROS_ZONE_TOL_R", "0.15") or 0.15)
    enabled = [x.strip() for x in (os.environ.get("ABUTRON_ROS_SYMBOLS", "").strip()
                                   or os.environ.get("ABUTRON_MACROSS_SYMBOLS", "XAUUSD.r,DE40")).split(",") if x.strip()]
    avail = set(avail if avail is not None else SYMS)
    h1_agree = [x.strip() for x in os.environ.get("ABUTRON_MACROSS_H1_AGREE_SYMBOLS", "").split(",") if x.strip()]
    if ros_nofilters():
        h1_agree = []
    info = {"source": str(ROS_JSON), "min_conf": min_conf, "max_age_s": max_age, "zone_tol_r": tol_r, "plans": {}}
    if _alc is not None:
        info["autolearn"] = {"version": _alc["version"], "min_conf": _alc["min_conf"], "disabled": sorted(_alc["disabled"]), "filters": _alc["filters"]}
    try:
        d = json.loads(ROS_JSON.read_text())
    except (OSError, ValueError) as exc:
        info["error"] = "ROS_PLANS_UNREADABLE:" + type(exc).__name__
        return [], info
    gen = d.get("generated_at")
    try:
        age = time.time() - dt.datetime.strptime(gen, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc).timestamp()
    except (TypeError, ValueError):
        age = 1e9
    info.update(generated_at=gen, age_s=int(age))
    b = next((x for x in d.get("brokers") or [] if x.get("broker") == "ic_markets"), None)
    if not b or b.get("status") not in ("OK", "PARTIAL"):
        info["error"] = "ROS_IC_BROKER_NOT_OK"
        return [], info
    try:
        _bs = (acct.get('specs') or {}).get('BTCUSD')
        if _bs and _btc_on():
            _btc_freeze_age(ROOT, float(_bs['bid']), float(_bs['ask']), time.time())
    except Exception:  # noqa: BLE001 - tracker only
        pass
    st = _ros_state()
    eps = _ros_episodes(gen)
    info["episodes_found"] = len(eps)
    out = []
    for s in b.get("symbols") or []:
        m = ROS_MAP.get(s.get("symbol"))
        if not m:
            continue                         # not tradeable here (EA allow list = XAUUSD, DE40)
        p = s.get("plan") or {}
        side = p.get("direction")
        conf = float(p.get("confidence") or 0)
        ep = eps.get(s.get("symbol")) or {}
        plan_id = ep.get("plan_id") or "%s|%s|%s" % (gen, "ic_markets", s.get("symbol"))
        episode = p.get("episode_id") or ep.get("episode_id")
        key = "%s|%s" % (episode or plan_id, side)
        zone = p.get("entry_zone") or {}
        rec = dict(symbol=m, side=side, source="research_os", stop_loss=p.get("stop"), take_profit=p.get("target"),
                   trigger="RESEARCH_OS", research_os={"ros_plan_id": plan_id, "ros_episode_id": episode, "ros_confidence": conf, "ros_status": p.get("status"),
                                                       "ros_scan_at": gen, "ros_entry_zone": zone})
        reason, px = None, None
        pstat = p.get("status")
        if _alc is not None:
            if pstat == "SHADOW_RETIRED" and p.get("shadow_status") == "PLAN":
                pstat = "PLAN"
            rec["research_os"]["ros_conf_calibrated"] = _al_cal(conf, _alc)
            rec["research_os"]["autolearn_version"] = _alc["version"]
            _bb = "AL_MARKET_DISABLED" if str(s.get("symbol") or "").upper() in _alc["disabled"] else None
        else:
            _bb = _book_block(s.get("symbol"))
        if _bb:
            reason = _bb
        elif m not in enabled:
            reason = "ROS_SYMBOL_NOT_ENABLED"
        elif MX.get(m) not in avail:
            reason = "ROS_NO_BROKER_DATA_" + str(MX.get(m))
        elif age > max_age or age < -60:
            reason = "ROS_PLAN_STALE_%ds" % age
        elif pstat != "PLAN" or side not in ("BUY", "SELL"):
            reason = "ROS_NOT_ACTIONABLE_%s" % (pstat or "NONE")
        elif conf + 1e-9 < min_conf:
            reason = "ROS_CONF_%.3f_BELOW_%.2f" % (conf, min_conf)
        elif key in st["acted"]:
            reason = "ROS_ALREADY_ACTED"
        elif _mo3_wait(st, key, gen):
            reason = "ROS_MAX_OPEN_3_WAIT_NEXT_SCAN"
        else:
            sp = acct["specs"][MX[m]]
            px = float(sp["ask"] if side == "BUY" else sp["bid"])
            stop, tgt = float(p["stop"]), float(p["target"])
            dist = float(p.get("stop_distance") or abs(float(p["entry"]) - stop))
            lo = min(float(zone.get("market", p["entry"])), float(zone.get("pullback", p["entry"])))
            hi = max(float(zone.get("market", p["entry"])), float(zone.get("pullback", p["entry"])))
            tol = tol_r * dist
            minsep = max(sp["stops_level"], sp["freeze_level"]) * sp["point"]
            rec["price"] = px
            if _btc_on() and _is_btc_sym(s.get("symbol"), m):
                _tick_age = time.time() + acct["offset"] - float(sp.get("tick_time_server") or 0)
                rec["btc_tick_age_s"] = round(_tick_age)
                try:
                    reason = _btc_quote_block(s, p, float(sp["bid"]), float(sp["ask"]), _tick_age, ROOT, d, "fp_markets", px)
                except Exception as exc:  # noqa: BLE001 - fail closed for BTC only
                    reason = "ROS_BTC_GUARD_ERROR_" + type(exc).__name__
                if reason is None:
                    try:
                        _dg = int(sp.get("digits") or 2)
                        stop, tgt, _geo = _btc_geometry(side, px, p, lambda v: round(v, _dg))
                        p = dict(p, stop=stop, target=tgt, stop_distance=_geo["dist"])
                        rec["stop_loss"], rec["take_profit"], rec["btc_geometry"] = stop, tgt, _geo
                    except (KeyError, TypeError, ValueError) as exc:
                        reason = str(exc) if str(exc).startswith("ROS_BTC") else "ROS_BTC_GEOMETRY_" + type(exc).__name__
            if reason is not None:
                rec["zone_check"] = None
            elif not (lo - tol <= px <= hi + tol):
                reason = "ROS_PRICE_OUTSIDE_ZONE"
                rec["zone_check"] = {"price": px, "lo": lo, "hi": hi, "tol": round(tol, 5)}
            elif (side == "BUY" and not (stop < px - minsep and tgt > px + minsep)) or \
                    (side == "SELL" and not (stop > px + minsep and tgt < px - minsep)):
                reason = "ROS_STOP_OR_TARGET_WRONG_SIDE"
            elif m in h1_agree:
                h1c = [x["close"] for x in bars[MX[m]].get("H1", []) if x["time"] + 3600 <= time.time()]
                hb = _h1_bias_side(h1c)
                rec["h1_bias"] = hb
                if hb != side:
                    reason = "H1_TREND_AGAINST"
        if reason is None and _alc is not None and px is not None:
            _af = _al_feats(bars.get(MX[m]) or {}, 1 if side == "BUY" else -1)
            rec["al_features"] = _af
            for _flt in _alc["filters"]:
                if _af.get(_flt) is not True:
                    reason = "AL_FILTER_%s_%s" % (_flt, "UNKNOWN" if _af.get(_flt) is None else "FAIL")
                    break
        info["plans"][s.get("symbol")] = {"side": side, "status": p.get("status"), "conf": conf,
                                         "result": reason or "CANDIDATE", "price": px}
        if reason:
            _dlog(dict(rec, decision="HOLD", reason=reason))
            continue
        cid = hashlib.sha1(("%s|%s|%s" % (key, CID, ROOT)).encode()).hexdigest()[:32]
        out.append(dict(candidate_id=cid, symbol=m, direction=side, price=px, stop_loss=float(p["stop"]),
                        take_profit=float(p["target"]), stop_dist=abs(px - float(p["stop"])),
                        macross_entry_trigger="RESEARCH_OS", macross_leg_key="ros|" + key, source="research_os",
                        ros_key=key, ros_plan_id=plan_id, ros_episode_id=episode, ros_confidence=conf,
                        ros_scan_at=gen, ros_entry_zone=zone, ros_plan_entry=p.get("entry"),
                        btc_geometry=rec.get("btc_geometry")))
    if rc_enabled():
        rcn = 0
        for rsym, p, sid, reason in rc_plans("ic_markets", max_age):
            m = ROS_MAP.get(rsym)
            side = p.get("direction")
            episode = p.get("episode_id")
            key = "%s|%s" % (episode, side)
            conf = float(p.get("confidence") or 0)
            zone = p.get("entry_zone") or {}
            rec = dict(symbol=m or rsym, side=side, source="research_os", stop_loss=p.get("stop"), take_profit=p.get("target"),
                       trigger="RESEARCH_CYCLE", rc_strategy_id=sid,
                       research_os={"ros_plan_id": episode, "ros_episode_id": episode, "ros_confidence": conf, "ros_status": p.get("status"),
                                    "ros_scan_at": p.get("_rc_gen"), "ros_entry_zone": zone, "rc_strategy_id": sid, "plan_source": p.get("source")})
            px = None
            if reason:
                pass                                   # not in demo / stale / not a research-cycle plan
            elif not m:
                reason = "RC_SYMBOL_UNMAPPED"
            elif m not in enabled:
                reason = "ROS_SYMBOL_NOT_ENABLED"
            elif MX.get(m) not in avail:
                reason = "ROS_NO_BROKER_DATA_" + str(MX.get(m))
            elif p.get("status") != "PLAN" or side not in ("BUY", "SELL") or not episode:
                reason = "ROS_NOT_ACTIONABLE_%s" % (p.get("status") or "NONE")
            elif key in st["acted"]:
                reason = "ROS_ALREADY_ACTED"
            elif _mo3_wait(st, key, p.get("_rc_gen")):
                reason = "ROS_MAX_OPEN_3_WAIT_NEXT_SCAN"
            else:                                      # confidence floor EXEMPT (strategy verified in_demo above)
                sp = acct["specs"][MX[m]]
                px = float(sp["ask"] if side == "BUY" else sp["bid"])
                stop, tgt = float(p["stop"]), float(p["target"])
                dist = float(p.get("stop_distance") or abs(float(p["entry"]) - stop))
                lo = min(float(zone.get("market", p["entry"])), float(zone.get("pullback", p["entry"])))
                hi = max(float(zone.get("market", p["entry"])), float(zone.get("pullback", p["entry"])))
                tol = tol_r * dist
                minsep = max(sp["stops_level"], sp["freeze_level"]) * sp["point"]
                rec["price"] = px
                _lim = p.get("rc_limit")   # pullback limit entry (9839 lineup/mtf plans only), David 11 Dec 2026 item B
                if _lim is not None and time.time() > float(p.get("rc_limit_expires_t") or 0):
                    reason = "RC_LIMIT_EXPIRED_UNFILLED"
                elif _lim is not None and ((side == "BUY" and px > float(_lim)) or (side == "SELL" and px < float(_lim))):
                    reason = "RC_LIMIT_WAIT_PULLBACK"; rec["limit"] = float(_lim)
                elif not (lo - tol <= px <= hi + tol):
                    reason = "ROS_PRICE_OUTSIDE_ZONE"
                    rec["zone_check"] = {"price": px, "lo": lo, "hi": hi, "tol": round(tol, 5)}
                elif (side == "BUY" and not (stop < px - minsep and tgt > px + minsep)) or \
                        (side == "SELL" and not (stop > px + minsep and tgt < px - minsep)):
                    reason = "ROS_STOP_OR_TARGET_WRONG_SIDE"
            info.setdefault("rc_plans", {})[episode or sid] = {"strategy_id": sid, "side": side, "conf": conf, "result": reason or "CANDIDATE", "price": px}
            if reason:
                _dlog(dict(rec, decision="HOLD", reason=reason))
                continue
            cid = hashlib.sha1(("%s|%s|%s" % (key, CID, ROOT)).encode()).hexdigest()[:32]
            out.append(dict(candidate_id=cid, symbol=m, direction=side, price=px, stop_loss=float(p["stop"]),
                            take_profit=float(p["target"]), stop_dist=abs(px - float(p["stop"])),
                            macross_entry_trigger="RESEARCH_CYCLE", macross_leg_key="rc|" + key, source="research_os",
                            ros_key=key, ros_plan_id=episode, ros_episode_id=episode, ros_confidence=conf,
                            ros_scan_at=p.get("_rc_gen"), ros_entry_zone=zone, ros_plan_entry=p.get("entry"),
                            rc_strategy_id=sid, plan_source=p.get("source")))
            rcn += 1
        info["rc_candidates"] = rcn
    info["candidates"] = len(out)
    return out, info


# ---------------------------------------------------------------- one pass

# ---------------------------------------------------------------- RC portfolio gate (David 11 Dec 2026 03:09 SAST, IC 9839 DEMO only)
# ABUTRON_RC_PORTFOLIO_GATE=opposite_block: a research-cycle (lineup/mtf) plan is HELD while this runner's EA (own magic) has an
# open or in-flight position on the same symbol in the OPPOSITE direction (no hedging between strategies). Not marked acted, so the
# plan may still enter later in its window if the opposite trade has closed. Open positions are never touched. Unset/other = off.
# Validated in /root/portfolio-gate-study (variant I): 2022-25 net +123.5R->+137.2R, PF 1.197->1.246, max DD 59.3R->44.3R;
# 2026 net +107.1R->+100.8R, PF 2.118->2.098, max DD 9.0R->8.0R (real costs 0.30, pullback entries + H4/London/Asia fixes).
def _rc_portfolio_gate(cand, acct, inflight, batch):
    """None = allowed; else dict with the hold reason."""
    if not cand.get("rc_strategy_id") or os.environ.get("ABUTRON_RC_PORTFOLIO_GATE", "").strip().lower() != "opposite_block":
        return None
    names = {cand.get("symbol"), MX.get(cand.get("symbol"))}
    opp = [p for p in acct.get("positions") or [] if p.get("magic") == acct.get("magic") and p.get("sym") in names
           and p.get("side") != cand.get("direction")]
    oppq = [x for x in list(inflight) + [(b["sym"], b["side"]) for b in batch] if x[0] in names and x[1] != cand.get("direction")]
    if opp or oppq:
        return {"reason": "RC_PORTFOLIO_GATE_OPPOSITE_OPEN", "mode": "opposite_block", "open_opposite": len(opp), "inflight_opposite": len(oppq)}
    return None


def run_pass():
    status = {"checked_utc": now_iso(), "connection_id_suffix": CID[-6:], "broker": BROKER, "server": SERVER,
              "mode": "IC_DEMO_MACROSS_M1", "orders_sent": 0}
    login, switch = crm()
    status["portal_switch"] = switch
    acct = read_account()
    if FILES.stat().st_uid == 0:
        raise Refuse("TERMINAL_FILES_OWNER_UNEXPECTED")
    uid, gid = FILES.stat().st_uid, FILES.stat().st_gid
    status.update(balance=acct["balance"], equity=acct["equity"], currency=acct["currency"],
                  open_positions=len(acct["positions"]), algo_trading=(acct["term_trade_allowed"], acct["acct_trade_expert"]),
                  guard="PASS_ICMarketsSC-Demo_DEMO",
                  other_strategy_positions=acct["other_positions"], broker_positions_total=acct["broker_positions_total"],
                  other_strategy_open_risk_usd=acct["other_open_risk_usd"],
                  open_risk_total_usd=round(sum(v[0] for v in (acct.get("prisk") or {}).values()) + acct["other_open_risk_usd"], 2))
    gmt, off, bars = read_bars()
    for s in SYMS:
        if s not in acct["specs"] or s not in bars:
            raise Refuse("SYMBOL_DATA_MISSING_" + s)
    # IC feed snapshot in the FP feed JSON shape (macross reads it read-only)
    feed_dir = ROOT / "feed"
    feed_dir.mkdir(exist_ok=True)
    avail = available_symbols(acct, bars)
    status["symbols_available"] = sorted(avail)
    quotes = {s: {"bid": acct["specs"][s]["bid"], "ask": acct["specs"][s]["ask"]} for s in SYMS}
    mapping = {b: {"actual": m} for m, b in MX_CORE.items()}
    write_json(feed_dir / (CID + ".json"), {
        "checked_at_utc": dt.datetime.fromtimestamp(min(gmt, acct["gmt"]), dt.timezone.utc).isoformat(),
        "execution_enabled": False, "orders_submitted": 0, "source": "IC_DEMO_ABXIC_TRADE_BARS_V1",
        "mapping": mapping, "bars": {s: bars[s] for s in SYMS}, "quotes": quotes})
    import abutron.agent.macross as mx
    import abutron.agent.entry_quality_gate as eq
    mx.FEED_DIR = str(feed_dir)
    mx.ARCHIVE = str(ROOT / "empty-closed-m5.sqlite3")   # no FP archive on IC (feed bars only)
    mx.entry_status = entry_status_factory(acct)
    ak, pend = reconcile()
    specs = {m: dict(acct["specs"][b], symbol=m) for m, b in MX.items() if b in avail}
    cands, info = mx.macross_candidates(None, {k: v for k, v in specs.items() if k in MX_CORE}, CID)
    status["macross"] = {k: info.get(k) for k in ("decision", "per_symbol")}
    status["entry_source"] = entry_source()
    if entry_source() == "research_os":
        # MACROSS new entries paused (reversible: unset ABUTRON_IC_ENTRY_SOURCE). Open positions are untouched.
        for c in cands:
            mx.mark_signal(c, "PAUSED_ENTRY_SOURCE_RESEARCH_OS")
            jlog("decisions.jsonl", dict(candidate_id=c["candidate_id"], symbol=c["symbol"], side=c["direction"],
                                         price=c["price"], trigger=c.get("macross_entry_trigger"), source="macross",
                                         decision="HOLD", reason="MACROSS_PAUSED_ENTRY_SOURCE_RESEARCH_OS"))
        status["mode"] = "IC_DEMO_RESEARCH_OS"
        cands, status["research_os"] = ros_candidates(acct, bars, avail)
    status["candidates"] = len(cands)
    if not cands:
        return status
    # account state for the 0512 entry-quality guards (server-time deals, like the FP export)
    now_server = time.time() + acct["offset"]
    h = {"now_server": now_server, "balance": acct["balance"], "offset": acct["offset"],
         "deals": [dict(type=d["type"], entry=d["entry"], pos=d["pos"], sym=BACK.get(d["sym"], d["sym"]), t=d["t"], net=d["net"])
                   for d in acct["deals"]],
         "positions": [dict(sym=BACK.get(p["sym"], p["sym"]), side=p["side"], pos=p["pos"]) for p in acct["positions"]]}
    inflight = [(r["symbol"], r["side"]) for r in pend]
    pend_entries = [{"sym": r["symbol"], "side": r["side"], "t": float(r.get("t", 0)) + acct["offset"]} for r in pend]
    cfg = eq.GateConfig.from_env()
    batch = []
    cap_budget, _ = mx.risk_pct(float(os.environ.get("ABUTRON_FP_PER_TRADE_PCT", "0.50")) / 100.0)
    for cand in cands:
        rec = dict(candidate_id=cand["candidate_id"], symbol=cand["symbol"], side=cand["direction"],
                   price=cand["price"], stop_loss=cand["stop_loss"], take_profit=cand["take_profit"],
                   trigger=cand.get("macross_entry_trigger"), source=cand.get("source", "macross"))
        if cand.get("source") == "research_os":
            rec["research_os"] = {k: cand.get(k) for k in ("ros_plan_id", "ros_episode_id", "ros_confidence", "ros_scan_at",
                                                            "ros_entry_zone", "ros_plan_entry", "rc_strategy_id", "plan_source",
                                                            "btc_geometry")}
        _nf = cand.get("source") == "research_os" and ros_nofilters()
        if _nf:
            rec["ros_no_filters"] = True
        _pg = _rc_portfolio_gate(cand, acct, inflight, batch)   # RC portfolio gate, 9839 only via env (off when unset)
        if _pg:
            _dlog(dict(rec, decision="HOLD", reason=_pg["reason"], portfolio_gate=_pg))
            continue
        if eq.entry_pause_active(time.time()) and not _nf:
            _mark(mx, cand, "ENTRY_PAUSE_SAST")
            _dlog(dict(rec, decision="HOLD", reason="ENTRY_PAUSE_SAST", window=eq.entry_pause_spec()))
            continue
        _nb = None   # news filter (IC demos only, ABUTRON_NEWS_FILTER=1): no NEW entries around high-impact news
        if os.environ.get("ABUTRON_NEWS_FILTER", "0").strip() == "1" and not _nf:
            try:
                import abutron.agent.news_blackout as _nbm
                _nb = _nbm.news_blackout(time.time(), cand["symbol"])
            except Exception as exc:   # fail closed: cannot evaluate the filter -> no new entry
                _nb = {"reason": "NEWS_FILTER_ERROR", "error": type(exc).__name__}
        if _nb:
            _mark(mx, cand, "NEWS_BLACKOUT")
            _dlog(dict(rec, decision="HOLD", reason="NEWS_BLACKOUT", news=_nb))
            continue
        _ml = None   # learner ML gate (IC DEMO only): shadow = score + log; enforce = hold NEW entries with E[R] < thr
        try:
            if _nf:
                raise RuntimeError("ROS_NO_FILTERS")
            if "/opt/abutron-learner/hook" not in sys.path:
                sys.path.append("/opt/abutron-learner/hook")
            import abutron_ml_gate as _mlg
            _ml = _mlg.score(str(ROOT)[-4:], cand)
            if _ml:
                _mlg.log(str(ROOT), str(ROOT)[-4:], cand, _ml)
        except Exception:   # never break the runner (fails open = unchanged book)
            _ml = None
        if _ml and _ml.get("block"):
            _mark(mx, cand, "ML_LOW_SCORE")
            _dlog(dict(rec, decision="HOLD", reason="ML_LOW_SCORE", ml=_ml))
            continue
        acct_state = eq.account_state_from_history(
            h, inflight + [(b["sym"], b["side"]) for b in batch], pend_entries + [dict(b, t=now_server) for b in batch])
        m5 = [(b["time"], b["open"], b["high"], b["low"], b["close"]) for b in bars[MX[cand["symbol"]]].get("M5", [])
              if b["time"] + 300 <= time.time()]
        m15 = [(b["time"], b["open"], b["high"], b["low"], b["close"]) for b in bars[MX[cand["symbol"]]].get("M15", [])
               if b["time"] + 900 <= time.time()]
        h1 = [(b["time"], b["open"], b["high"], b["low"], b["close"]) for b in bars[MX[cand["symbol"]]].get("H1", [])
              if b["time"] + 3600 <= time.time()]
        dec = eq.evaluate(cand["symbol"], cand["direction"], m5 or None, m15 or None, acct_state, cfg, h1=h1 or None)
        drop = {"TREND_MISALIGNED", "HTF_TREND_V2_AGAINST", "DATA_MISSING_ATR", "DATA_MISSING_TREND",
                "DATA_MISSING_HTF", "SAME_SYMBOL_SIDE_ALREADY_OPEN", "SYMBOL_COOLDOWN",
                "TWO_STRIKES_SYMBOL_SIDE_OFF_TODAY"}
        if os.environ.get("ABUTRON_MACROSS_LOSS_PAUSE", "1").strip() == "0":
            drop |= {"ACCOUNT_LOSS_STREAK_PAUSE", "LOSS_STREAK_CALC_ERROR"}
        if os.environ.get("ABUTRON_MACROSS_HTF_VETO", "0").strip() == "1":   # p48
            drop -= {"HTF_TREND_V2_AGAINST"}
        _gold_hard = cand["symbol"] == "XAUUSD.r" and os.environ.get("ABUTRON_IC_GOLD_TREND_HARD", "0").strip() == "1"
        if _gold_hard:
            drop = drop - {"TREND_MISALIGNED"}
        if cand.get("source") == "research_os":
            drop = drop - {"SAME_SYMBOL_SIDE_ALREADY_OPEN"}
        reasons = [r for r in dec.reasons if r not in drop and not r.startswith("SIDE_BRAKE_")]
        if _nf:
            _gold_hard = False
            rec["gate_ignored_no_filters"] = list(reasons)
            reasons = []
        if _gold_hard:
            reasons = ["TREND_MISALIGNED_BLOCK" if r == "TREND_MISALIGNED" else r for r in reasons]
            _gt = gold_trend_check(cand["direction"], cand["price"], m5, h1)
            rec["gold_trend"] = _gt["detail"]
            reasons += _gt["blocks"]
        rec["gate"] = {"reasons_all": dec.reasons, "blocking": reasons, "counters": dec.counters,
                       "htf_m15": ((dec.htf or {}).get("m15") or {}).get("state") if dec.htf else None}
        if reasons:
            _mark(mx, cand, "GATE_BLOCKED_" + "+".join(reasons))
            _dlog(dict(rec, decision="HOLD", reason="ENTRY_QUALITY_" + "+".join(reasons)))
            continue
        sp = specs[cand["symbol"]]
        try:
            loss_per_lot = abs(float(cand["price"]) - float(cand["stop_loss"])) / sp["tick_size"] * sp["tick_value_loss"]
            if not loss_per_lot > 0:
                raise ValueError("LOSS_PER_LOT_INVALID")
            from decimal import Decimal as D, ROUND_FLOOR
            raw = D(str(acct["equity"] * cap_budget / loss_per_lot))
            step = D(str(sp["volume_step"]))
            vol = float((raw / step).to_integral_value(rounding=ROUND_FLOOR) * step)
            vmin = float(sp["volume_min"])
            vmax = min(float(sp["volume_max"]), IC_EA_MAX_LOT.get(MX[cand["symbol"]], 0.0))
            if vol > vmax:
                vol = float((D(str(vmax)) / step).to_integral_value(rounding=ROUND_FLOOR) * step)   # clamp to broker/EA max
            _szi = None
            if _ladder_on():
                _LL = _ladder_mod()
                _eq = float(acct["equity"])
                _lad = _LL.ladder_lot(_eq, vmin, float(sp["volume_step"]), vmax)
                _lad_full = _LL.ladder_lot(_eq, vmin, float(sp["volume_step"]), 1e9)
                _lrisk = _lad * loss_per_lot
                _lpct = _lrisk * 100.0 / _eq
                if _lrisk > _eq + 1e-9:
                    raise ValueError("LADDER_STOP_RISK_%.0fPCT_ABOVE_100PCT" % _lpct)
                _lmpl = _ic_mpl(MX[cand["symbol"]])
                if not _lmpl or _lmpl <= 0:
                    raise ValueError("LADDER_MARGIN_UNKNOWN")
                _lneed, _lfree = _lmpl * _lad, acct.get("margin_free")
                if _lfree is None or _lneed > float(_lfree) * 0.5 + 1e-9:
                    raise ValueError("LADDER_MARGIN_%.2f_ABOVE_50PCT_OF_FREE_%s" % (_lneed, _lfree))
                _lpr = acct.get("prisk") or {}
                if len(_lpr) != len(acct["positions"]) or not all(v[1] for v in _lpr.values()):
                    raise ValueError("LADDER_OPEN_RISK_UNPROVEN")
                if not acct.get("other_risk_proved", True):
                    raise ValueError("LADDER_OTHER_STRATEGY_RISK_UNPROVEN")
                _lopen = sum(v[0] for v in _lpr.values()) + sum(b.get("risk", 0.0) for b in batch) + acct.get("other_open_risk_usd", 0.0)
                if _lopen + _lrisk > _eq + 1e-9:
                    raise ValueError("LADDER_OPEN_%.0fPCT_PLUS_%.0fPCT_ABOVE_100PCT" % (_lopen * 100.0 / _eq, _lpct))
                vol = _lad
                _szi = {"volume": _lad, "target_pct": round(_lpct, 3), "sizer": "lot_ladder_v1", "ladder": True, "ladder_lot_unclamped": _lad_full,
                        "clamped_to_ea_max": _lad < _lad_full - 1e-9, "risk_usd": round(_lrisk, 2), "risk_pct": round(_lpct, 3), "equity": round(_eq, 2),
                        "loss_per_lot": round(float(loss_per_lot), 4), "margin_needed": round(_lneed, 2), "margin_free": _lfree,
                        "open_risk_usd": round(_lopen, 2)}
            elif _sizer_on():
                try:
                    _szi = _demo_sizer().size(equity=float(acct["equity"]), risk_pct=_sizer_risk_pct(),
                                              loss_per_lot=float(loss_per_lot), vmin=vmin, vmax=vmax,
                                              step=float(sp["volume_step"]), minlot_max_pct=_sizer_minlot_max())
                except ValueError as _se:
                    if not (_floor_on() and str(_se).startswith("SIZER_MINLOT_RISK_")):
                        raise
                    _szi = _minlot_floor(acct, MX[cand["symbol"]], loss_per_lot, vmin, vmax, str(_se))
                vol = _szi["volume"]
            else:
                if (vol <= 0 or vol + 1e-9 < vmin) and _nf:
                    # t305u: 2 % buys less than the broker minimum -> the minimum lot, no % ceiling (EA max lot still applies)
                    if not vmin <= vmax:
                        raise ValueError("IC_MINLOT_ABOVE_EA_MAX_LOT")
                    vol = vmin
                if (vol <= 0 or vol + 1e-9 < vmin) and cand["symbol"] == "XAUUSD.r" and ic_gold_fixed_lot() is not None \
                        and os.environ.get("ABUTRON_IC_GOLD_MINLOT_FALLBACK", "0").strip() == "1":
                    # 9310 only: 2 % buys less than the 0.01 minimum -> David's 22:46 SAST choice (0.01, 10 % / $20 ceiling).
                    plan = ic_gold_plan(cand, sp, acct["equity"])
                    rec["plan"] = plan
                    raise _GoldPlanned()
                if (vol <= 0 or vol + 1e-9 < vmin) and cand.get("source") == "research_os" \
                        and os.environ.get("ABUTRON_IC_MINLOT_FALLBACK_ALL", "0").strip() == "1":
                    # allsym (t299u): 2 % buys less than the broker minimum -> the minimum lot when its stop risk <= the ceiling
                    _ceil = min(float(os.environ.get("ABUTRON_IC_MINLOT_MAX_RISK_PCT", "10") or 10), 10.0) / 100.0
                    _risk = vmin * loss_per_lot
                    if not (vmin <= vmax and _risk <= acct["equity"] * _ceil):
                        raise ValueError("IC_MINLOT_RISK_ABOVE_%g_PCT:min_lot_%g_risk_%.1fPCT" % (
                            _ceil * 100, vmin, _risk * 100.0 / acct["equity"]))
                    vol = vmin
                if vol <= 0 or vol + 1e-9 < vmin:
                    # 1636 template on IC (David 3 Dec 23:06 SAST): never trade a hidden high risk below min lot -> flag, no order.
                    raise ValueError("IC_BELOW_MIN_LOT_AT_%.2fPCT:min_lot_%g_risk_%.1fPCT" % (
                        cap_budget * 100, vmin, vmin * loss_per_lot * 100.0 / acct["equity"]))
            plan = {"volume": vol, "estimated_stop_risk_usd": round(vol * loss_per_lot, 2), "macross_lot_mode": "ic_auto",
                    "risk_budget_pct": round(cap_budget * 100, 3),
                    "stop_risk_pct_of_equity": round(vol * loss_per_lot * 100.0 / acct["equity"], 2)}
            plan = mx.apply_lot_mode(plan, sp, cand["symbol"])
            if _szi is not None:
                plan = dict(plan, risk_budget_pct=_szi["target_pct"], sizer=_szi)
            if _nf:
                # Owner-risk compatibility (t305u follow-up): the owner risk publisher marks this IC DEMO "unreconciled"
                # when its total open stop risk > 20 % of equity, which switches OFF the sibling FP DEMO's CRM ACK
                # (9310 -> FP 0512, 9839 -> FP 1622). Shrink the lot to fit under ABUTRON_IC_OWNER_RISK_MAX_PCT x 0.95; skip
                # if even the minimum lot does not fit. 0 = off.
                _omax = float(os.environ.get("ABUTRON_IC_OWNER_RISK_MAX_PCT", "20") or 0) / 100.0
                if _szi is not None and _szi.get("ladder"):
                    _omax = 0.0   # ladder: the 100 % total-open-risk rule above replaces the 20 % owner-risk shrink
                if _omax > 0:
                    _pr = acct.get("prisk") or {}
                    if len(_pr) != len(acct["positions"]) or not all(v[1] for v in _pr.values()):
                        raise ValueError("IC_OWNER_RISK_OPEN_RISK_UNPROVEN")
                    if not acct.get("other_risk_proved", True):
                        raise ValueError("IC_OWNER_RISK_OTHER_STRATEGY_UNPROVEN")
                    _open = sum(v[0] for v in _pr.values()) + sum(b.get("risk", 0.0) for b in batch) + acct.get("other_open_risk_usd", 0.0)
                    _gp = _omax * 0.95
                    try:   # 9310 only (env set in its drop-in): explicit guard %, hard-capped 34 (1 pt under the 35 % publisher line)
                        _g = float(os.environ.get("ABUTRON_IC_OWNER_RISK_GUARD_PCT", "0") or 0)
                        if 0 < _g <= 34.0:
                            _gp = _g / 100.0
                    except ValueError:
                        pass
                    _room = acct["equity"] * _gp - _open
                    if _szi is not None and _szi.get("minlot_floor"):
                        if [k for k, v in _pr.items() if v[0] > acct["equity"] * 0.20]:
                            raise ValueError("FLOOR_BLOCKED_OPEN_TRADE_STOP_RISK_OVER_20PCT")
                        if not acct["positions"] and not inflight and not batch:
                            _room = float("inf")   # first position: the floor trade may bypass the open-risk cap
                            plan = dict(plan, floor_first_position_cap_bypassed=True)
                    if plan["volume"] * loss_per_lot > _room:
                        _v = float((D(str(max(_room, 0.0) / loss_per_lot)) / step).to_integral_value(rounding=ROUND_FLOOR) * step)
                        if _v + 1e-9 < vmin:
                            raise ValueError("IC_OWNER_RISK_20PCT_FULL:open_%.2f_room_%.2f_minlot_risk_%.2f" % (
                                _open, _room, vmin * loss_per_lot))
                        plan = dict(plan, volume=_v, estimated_stop_risk_usd=round(_v * loss_per_lot, 2),
                                    stop_risk_pct_of_equity=round(_v * loss_per_lot * 100.0 / acct["equity"], 2),
                                    owner_risk_shrunk=True)
        except _GoldPlanned:
            pass
        except (KeyError, ValueError, TypeError, ZeroDivisionError) as exc:
            _mark(mx, cand, "SIZING_" + type(exc).__name__ + ":" + str(exc)[:60])
            _dlog(dict(rec, decision="HOLD", reason="SIZING_" + str(exc)[:80]))
            continue
        rec["plan"] = plan
        if (plan.get("sizer") or {}).get("ladder"):
            rec["ladder"] = {k: plan["sizer"].get(k) for k in ("volume", "risk_usd", "risk_pct", "equity", "margin_needed", "margin_free", "open_risk_usd", "ladder_lot_unclamped", "clamped_to_ea_max")}
            jlog("ladder_trades.jsonl", dict(candidate_id=cand["candidate_id"], symbol=cand["symbol"], side=cand["direction"], real_risk_pct=plan["sizer"]["risk_pct"],
                                             stop_dist=round(abs(float(cand["price"]) - float(cand["stop_loss"])), 5), **rec["ladder"]))
        if (plan.get("sizer") or {}).get("minlot_floor"):
            rec["minlot_floor"] = {"real_risk_pct": plan["sizer"]["risk_pct"], "risk_usd": plan["sizer"]["risk_usd"],
                                   "margin_needed": plan["sizer"]["margin_needed"], "margin_free": plan["sizer"]["margin_free"],
                                   "first_position_cap_bypassed": bool(plan.get("floor_first_position_cap_bypassed"))}
            jlog("floor_trades.jsonl", dict(candidate_id=cand["candidate_id"], symbol=cand["symbol"], side=cand["direction"],
                                            stop_dist=round(abs(float(cand["price"]) - float(cand["stop_loss"])), 5), **rec["minlot_floor"]))
        if os.environ.get("ABUTRON_IC_DRY_RUN", "0").strip() == "1":
            _dlog(dict(rec, decision="WOULD_SEND", reason="IC_DRY_RUN_NOT_SENT"))
            continue
        if switch.get("desired_enabled") != 1:
            _mark(mx, cand, "SWITCH_OFF_NOT_SENT")
            _dlog(dict(rec, decision="WOULD_SEND", reason="PORTAL_SWITCH_OFF_NOT_SENT"))
            continue
        if (ROOT / "IC_TRADING_KILL").exists():
            _mark(mx, cand, "KILL_FILE_NOT_SENT")
            _dlog(dict(rec, decision="HOLD", reason="IC_TRADING_KILL"))
            continue
        _mark(mx, cand, "RESERVED")
        batch.append({"sym": cand["symbol"], "side": cand["direction"], "risk": float(plan.get("estimated_stop_risk_usd") or 0.0)})
        rid, ack = send_request(cand, plan, login, uid, gid)
        status["orders_sent"] += 1
        _dlog(dict(rec, decision="SENT", request_id=rid, ack=ack))
        if ack:
            jlog("orders.jsonl", dict(ack, kind="ACK", candidate_id=cand["candidate_id"], symbol=cand["symbol"],
                                      side=cand["direction"]))
            if _mo3_on() and cand.get("source") == "research_os" and _mo3_is_reject(ack) \
                    and _mo3_release(cand["ros_key"], cand.get("ros_scan_at"), rid):
                _dlog(dict(rec, decision="HOLD", reason="ROS_EA_MAX_OPEN_3_UNMARKED_RETRY_NEXT_SCAN", request_id=rid))
    return status


def main():
    ROOT.mkdir(parents=True, exist_ok=True)
    arch = ROOT / "empty-closed-m5.sqlite3"
    if not arch.exists():
        with sqlite3.connect(str(arch)) as c:
            c.execute("create table closed_m5(account text, symbol text, start_time_utc integer, open real, high real,"
                      " low real, close real)")
    try:
        st = run_pass()
        st["status"] = "OK"
        code = 0
    except Refuse as exc:
        st = {"checked_utc": now_iso(), "status": "REFUSED", "reason": str(exc), "orders_sent": 0}
        code = 0
    except Exception as exc:  # noqa: BLE001 - fail closed, nothing sent
        st = {"checked_utc": now_iso(), "status": "ERROR", "reason": type(exc).__name__ + ":" + str(exc)[:200],
              "orders_sent": 0}
        code = 1
    write_json(ROOT / "status.json", st)
    print(json.dumps({k: st.get(k) for k in ("status", "reason", "orders_sent", "candidates", "portal_switch", "guard")},
                     default=str))
    return code


if __name__ == "__main__":
    sys.exit(main())
