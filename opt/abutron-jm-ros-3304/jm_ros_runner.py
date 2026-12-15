#!/usr/bin/env python3
"""ABUTRON Research OS lineup on JustMarkets LIVE 3304 (cent account, USC) - separate instance of the IC 9839 lineup.

David Walker 11 Dec 2026 03:17 SAST: "I NEED JUST MARKET LIVE TO TRADE RESEARCH OS ALSO".

Same plans and logic as IC DEMO 9839 (imported read-only from /opt/abutron-ic-demo-trading/ic_demo_runner.py, never edited here):
lineup allowlist (4 strategies), research-cycle plan files (main + MTF + lineup), H4/London/Asia-x2 fixes (in the plan writers + RC_FIX_H4),
pullback limit entries (RC_LIMIT_WAIT_PULLBACK), portfolio gate (opposite_block), main-scan block (ROS book allowlist).

MODE: JM_ROS_MODE=LOG_ONLY is the only mode this file implements. It evaluates every plan and logs each decision with the lot and USC
risk it WOULD use; it never writes an order request (there is no request writer in this file). Reason (sizing check 11 Dec 2026):
JM XAUUSD.c 0.01 lot = 1 USC per 1.00 price move, lineup stops are ~6-400 USD, so the minimum lot risks far more than 3 % of ~66 USC.
Going live also needs the JM EA to accept a separate magic (AbutronJustMarketsTraderV1 only routes magic 731304 = the TG copier).

Hard guards (fail closed -> REFUSED, nothing evaluated): pinned JM connection id, allow-list file, CRM row JustMarkets/LIVE/
JustMarkets-LIVE7/CONNECTED/approved/login ...3304 (read-only SQLite), EA bind file (same cid/login/server/LIVE), EA state fresh
(<= 30 s) with GUARD OK, server JustMarkets-LIVE7, TRADE_MODE LIVE, currency USC. Portal switch = CRM desired_enabled AND the EA's
ABXVP_ENABLE_V1.txt (written by abutron-tg-copier) without ABXVP_KILL_V1.txt; reported every pass. Kill file: <ROOT>/JM_ROS_KILL.
Never writes the CRM, never touches positions, never writes into the terminal Files folder.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import sqlite3
import sys
import time
from decimal import Decimal as D, ROUND_FLOOR
from pathlib import Path

PINNED_CID = "8fc2da24c2eca29ff1c759a6ea210c55"
LOGIN_SUFFIX = "3304"
SERVER = "JustMarkets-LIVE7"
BROKER = "JustMarkets"
SYM = "XAUUSD"            # EA canonical name (broker symbol XAUUSD.c)
RUNNER_SYM = "XAUUSD.r"   # name used by ic_demo_runner / research plans
STATE_MAX_AGE_S = 30
IC_RUNNER_DIR = os.environ.get("JM_ROS_IC_RUNNER_DIR", "/opt/abutron-ic-demo-trading")
CID = os.environ.get("ABUTRON_IC_CID", "")
ROOT = Path(os.environ.get("ABUTRON_DATA_ROOT", "/var/lib/abutron-jm-ros-3304"))
FILES = Path(os.environ.get("JM_ROS_FILES_DIR", "/var/lib/private/abutron-client-mt5-%s/terminal/MQL5/Files" % CID))
CRM_DB = os.environ.get("JM_ROS_CRM_DB", "/var/lib/apex-signup/accounts.sqlite3")
ALLOW = Path(os.environ.get("JM_ROS_ALLOW_FILE", "/etc/abutron/justmarkets-live-trading.allow"))
FORBIDDEN_ROOTS = ("/var/lib/abutron-ic-demo-9839", "/var/lib/abutron-ic-demo-9310")


class Refuse(Exception):
    pass


def now_iso():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fenv(name, default):
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return float(default)


def write_json(p: Path, body):
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(body, indent=1, default=str, sort_keys=True))
    os.replace(tmp, p)


def jlog(name, rec):
    p = ROOT / name
    if p.exists() and p.stat().st_size > 20_000_000:
        os.replace(p, p.with_suffix(p.suffix + ".1"))
    with open(p, "a") as fh:
        fh.write(json.dumps(dict(rec, ts_utc=now_iso()), default=str) + "\n")


# ---------------------------------------------------------------- guards
def check_identity():
    if CID != PINNED_CID:
        raise Refuse("CID_NOT_PINNED_JM_3304")
    if str(ROOT).rstrip("/") in FORBIDDEN_ROOTS:
        raise Refuse("DATA_ROOT_IS_AN_IC_RUNNER")
    mode = os.environ.get("JM_ROS_MODE", "LOG_ONLY").strip().upper()
    if mode != "LOG_ONLY":
        raise Refuse("MODE_%s_NOT_IMPLEMENTED_LOG_ONLY_ONLY" % mode)
    try:
        ok = CID in [x.strip() for x in ALLOW.read_text().splitlines() if x.strip() and not x.strip().startswith("#")]
    except OSError:
        ok = False
    if not ok:
        raise Refuse("JM_NOT_ALLOWLISTED")


def crm():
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
    if broker != BROKER or env != "LIVE" or server != SERVER:
        raise Refuse("CRM_NOT_JM_LIVE7")
    if not str(ref or "").endswith(LOGIN_SUFFIX):
        raise Refuse("CRM_LOGIN_NOT_3304")
    if status != "CONNECTED" or not binding or owner != "approved":
        raise Refuse("CRM_NOT_CONNECTED:" + str(status))
    return str(ref), {"desired_enabled": (sw[0] if sw else None), "effective_enabled": (sw[1] if sw else None),
                      "last_error": (sw[2] if sw else None)}


def read_bind(login):
    try:
        ln = (FILES / "ABXJM_TRADE_BIND_V1.txt").read_text(errors="strict").splitlines()
    except (OSError, UnicodeError):
        raise Refuse("EA_BIND_MISSING")
    if len(ln) < 5 or ln[0].strip() != "ABXJM_TRADE_BIND_V1" or ln[1].strip() != CID or ln[2].strip() != login \
            or ln[3].strip().lower() != SERVER.lower() or ln[4].strip() != "LIVE":
        raise Refuse("EA_BIND_MISMATCH")


def read_state():
    try:
        ln = (FILES / "ABXVP_STATE_V1.txt").read_text(errors="strict").splitlines()
    except (OSError, UnicodeError):
        raise Refuse("EA_STATE_MISSING")
    if len(ln) < 5 or ln[0] != "ABXVP_STATE_V1" or ln[1] != CID or not ln[-1].startswith("END\t"):
        raise Refuse("EA_STATE_HEADER")
    if int(ln[-1].split("\t")[1]) != len(ln) - 5:
        raise Refuse("EA_STATE_COUNT")
    gmt, off = int(ln[2]), int(round(int(ln[3]) / 1800.0)) * 1800
    age = time.time() - gmt
    if not -5 <= age <= STATE_MAX_AGE_S:
        raise Refuse("EA_STATE_STALE:%d" % age)
    rows = [x.split("\t") for x in ln[4:-1]]
    kv = {r[0]: r[1] for r in rows if len(r) == 2}
    if kv.get("GUARD") != "OK":
        raise Refuse("EA_GUARD_" + str(kv.get("GUARD")))
    if (kv.get("SERVER") or "").lower() != SERVER.lower() or kv.get("TRADE_MODE") != "LIVE":
        raise Refuse("ACCOUNT_NOT_JM_LIVE7")
    if (kv.get("CURRENCY") or "").upper() != "USC":
        raise Refuse("ACCOUNT_NOT_USC")
    spec = None
    tick = None
    pos = []
    for r in rows:
        if r[0] == "SPEC" and len(r) == 13 and r[1] == SYM:
            spec = r
        elif r[0] == "TICK" and len(r) >= 5 and r[1] == SYM:
            tick = r
        elif r[0] == "POS" and len(r) >= 10:
            pos.append(dict(ticket=int(r[1]), sym=r[2], side=("BUY" if r[3] == "0" else "SELL"), price=float(r[4]), sl=float(r[5]),
                            tp=float(r[6]), volume=float(r[7]), magic=int(os.environ.get("JM_COPIER_MAGIC", "731304")), pos=str(r[9])))
    if not spec or not tick:
        raise Refuse("EA_SPEC_MISSING_XAUUSD")
    s = dict(symbol=SYM, digits=int(spec[2]), bid=float(spec[3]), ask=float(spec[4]), contract_size=float(spec[5]),
             stops_level=int(spec[6]), freeze_level=int(spec[7]), volume_min=float(spec[8]), volume_step=float(spec[9]),
             volume_max=float(spec[10]), filling=int(spec[11]), point=float(spec[12]), tick_size=float(tick[2]),
             tick_value_loss=float(tick[3]), tick_value_profit=float(tick[3]), tick_time_server=gmt + off, trade_mode=4)
    if not (s["bid"] > 0 and s["ask"] >= s["bid"] and s["tick_size"] > 0 and s["tick_value_loss"] > 0 and s["volume_min"] > 0):
        raise Refuse("EA_SPEC_INVALID")
    return dict(gmt=gmt, offset=off, equity=float(kv["EQUITY"]), balance=float(kv["BALANCE"]), currency="USC",
                enabled_flag=kv.get("ENABLED") == "1", killed_flag=kv.get("KILLED") == "1",
                algo=(kv.get("TERM_TRADE_ALLOWED"), kv.get("ACCT_TRADE_EXPERT")), spec=s, copier_positions=pos)


def scalper_open():
    """Open positions of the EA's own range scalper (magic 731305), from ABXRS_STATE_V1 (None = unknown/stale)."""
    try:
        ln = (FILES / "ABXRS_STATE_V1.txt").read_text(errors="replace").splitlines()
        if ln[0] != "ABXRS_STATE_V1" or time.time() - int(ln[1]) > 120:
            return None
        kv = dict(x.split("\t", 1) for x in ln[2:] if "\t" in x)
        return int(kv.get("OPEN", "x"))
    except (OSError, ValueError, IndexError):
        return None


def switch_state(sw):
    crm_on = sw.get("desired_enabled") == 1
    flag = (FILES / "ABXVP_ENABLE_V1.txt").exists() and not (FILES / "ABXVP_KILL_V1.txt").exists()
    return {"crm_desired": sw.get("desired_enabled"), "crm_effective": sw.get("effective_enabled"),
            "ea_enable_flag": flag, "on": bool(crm_on and flag)}


# ---------------------------------------------------------------- sizing (USC)
def size(equity, price, stop, spec, risk_pct, minlot_max_pct, max_lot):
    """(volume or None, info). Risk-based lot at risk_pct of equity; below the broker min -> min lot only if its risk <= minlot_max_pct."""
    lpl = abs(float(price) - float(stop)) / spec["tick_size"] * spec["tick_value_loss"]   # USC per 1.00 lot at the stop
    if not lpl > 0:
        return None, {"reason": "JM_LOSS_PER_LOT_INVALID"}
    step, vmin = D(str(spec["volume_step"])), float(spec["volume_min"])
    vmax = min(float(spec["volume_max"]), max_lot)
    vol = float((D(str(equity * risk_pct / 100.0 / lpl)) / step).to_integral_value(rounding=ROUND_FLOOR) * step)
    vol = min(vol, float((D(str(vmax)) / step).to_integral_value(rounding=ROUND_FLOOR) * step))
    mr = vmin * lpl
    info = {"stop_dist": round(abs(float(price) - float(stop)), 2), "usc_per_lot_at_stop": round(lpl, 2),
            "minlot": vmin, "minlot_risk_usc": round(mr, 2), "minlot_risk_pct": round(mr * 100.0 / equity, 2),
            "risk_target_pct": risk_pct, "minlot_max_pct": minlot_max_pct}
    if vol + 1e-9 < vmin:
        if mr <= equity * minlot_max_pct / 100.0 + 1e-9:
            vol = vmin
            info["minlot_used"] = True
        else:
            return None, dict(info, reason="JM_MINLOT_RISK_ABOVE_%gPCT" % minlot_max_pct, would_volume=vmin,
                              would_risk_usc=round(mr, 2), would_risk_pct=round(mr * 100.0 / equity, 2))
    return vol, dict(info, volume=vol, risk_usc=round(vol * lpl, 2), risk_pct=round(vol * lpl * 100.0 / equity, 2))


def open_risk_usc(positions, spec, rs_open, rs_max_usc):
    """USC stop risk of the copier's open positions (+ scalper estimate). None = unproven (a position without SL / scalper unknown)."""
    tot = 0.0
    for p in positions:
        if not p["sl"] > 0:
            return None
        tot += abs(p["price"] - p["sl"]) / spec["tick_size"] * spec["tick_value_loss"] * p["volume"]
    if rs_open is None:
        return None
    return tot + rs_open * rs_max_usc


# ---------------------------------------------------------------- one pass
def load_ic_runner():
    if IC_RUNNER_DIR not in sys.path:
        sys.path.insert(0, IC_RUNNER_DIR)
    import ic_demo_runner as R
    if str(R.ROOT) != str(ROOT) or R.CID != CID:
        raise Refuse("IC_RUNNER_ENV_MISMATCH")
    return R


def run_pass():
    check_identity()
    login, sw = crm()
    read_bind(login)
    a = read_state()
    st = {"checked_utc": now_iso(), "mode": "JM_LIVE_RESEARCH_OS_LOG_ONLY", "guard": "PASS_%s_LIVE_%s" % (SERVER, LOGIN_SUFFIX),
          "balance": a["balance"], "equity": a["equity"], "currency": "USC", "algo_trading": a["algo"],
          "copier_positions": len(a["copier_positions"]), "orders_sent": 0}
    sws = switch_state(sw)
    st["portal_switch"] = sws
    R = load_ic_runner()
    try:
        st["ic_runner_sha256"] = hashlib.sha256(Path(R.__file__).read_bytes()).hexdigest()[:16]
    except OSError:
        pass
    magic = int(os.environ.get("JM_ROS_MAGIC", "731306"))
    acct = {"specs": {SYM: a["spec"]}, "offset": a["offset"], "magic": magic, "positions": list(a["copier_positions"]),
            "equity": a["equity"]}
    cands, info = R.ros_candidates(acct, {}, {SYM})
    st["research_os"] = info
    st["candidates"] = len(cands)
    risk_pct = fenv("JM_ROS_RISK_PCT", 2.0)
    minlot_max = min(fenv("JM_ROS_MINLOT_MAX_PCT", 3.0), 3.0)
    max_open = min(int(fenv("JM_ROS_MAX_OPEN", 3)), 3)
    cap_pct = fenv("JM_ROS_ACCOUNT_OPEN_RISK_MAX_PCT", 20.0)
    max_lot = min(fenv("JM_ROS_MAX_LOT", 0.10), 1.0)
    rs_open = scalper_open()
    st["scalper_open"] = rs_open
    batch = []
    for cand in cands:
        rec = dict(candidate_id=cand["candidate_id"], symbol=SYM, side=cand["direction"], price=cand["price"],
                   stop_loss=cand["stop_loss"], take_profit=cand["take_profit"], trigger=cand.get("macross_entry_trigger"),
                   source="research_os", account="JM_LIVE_3304", magic=magic, mode="LOG_ONLY", portal_switch=sws,
                   research_os={k: cand.get(k) for k in ("ros_plan_id", "ros_episode_id", "ros_confidence", "ros_scan_at",
                                                         "ros_entry_zone", "ros_plan_entry", "rc_strategy_id", "plan_source")})
        pg = R._rc_portfolio_gate(cand, acct, [], batch)
        if pg:
            R._dlog(dict(rec, decision="HOLD", reason=pg["reason"], portfolio_gate=pg))
            continue
        own_open = len([p for p in acct["positions"] if p["magic"] == magic]) + len(batch)
        if own_open >= max_open:
            R._dlog(dict(rec, decision="HOLD", reason="JM_MAX_OPEN_%d" % max_open))
            continue
        vol, sz = size(a["equity"], cand["price"], cand["stop_loss"], a["spec"], risk_pct, minlot_max, max_lot)
        rec["sizing"] = sz
        if vol is None:
            R._dlog(dict(rec, decision="HOLD", reason=sz["reason"]))
            continue
        orisk = open_risk_usc(a["copier_positions"], a["spec"], rs_open, fenv("JM_ROS_SCALPER_RISK_USC_PER_POS", 9.0))
        if orisk is None:
            R._dlog(dict(rec, decision="HOLD", reason="JM_ACCOUNT_OPEN_RISK_UNPROVEN"))
            continue
        orisk += sum(b["risk"] for b in batch)
        rec["account_open_risk"] = {"open_usc": round(orisk, 2), "new_usc": sz["risk_usc"], "cap_pct": cap_pct,
                                    "cap_usc": round(a["equity"] * cap_pct / 100.0, 2)}
        if orisk + sz["risk_usc"] > a["equity"] * cap_pct / 100.0 + 1e-9:
            R._dlog(dict(rec, decision="HOLD", reason="JM_ACCOUNT_OPEN_RISK_CAP_%gPCT" % cap_pct))
            continue
        if (ROOT / "JM_ROS_KILL").exists():
            R._dlog(dict(rec, decision="HOLD", reason="JM_ROS_KILL"))
            continue
        # LOG-ONLY: the decision a live instance would take; nothing is written to the terminal.
        R._mark(None, cand, "RESERVED")
        batch.append({"sym": RUNNER_SYM, "side": cand["direction"], "risk": sz["risk_usc"]})
        R._dlog(dict(rec, decision="WOULD_SEND", reason="JM_LOG_ONLY_NOT_SENT" if sws["on"] else "JM_LOG_ONLY_SWITCH_OFF_NOT_SENT"))
    st["would_send"] = len(batch)
    return st


def main():
    ROOT.mkdir(parents=True, exist_ok=True)
    try:
        st = run_pass()
        st["status"] = "OK"
        code = 0
    except Refuse as exc:
        st = {"checked_utc": now_iso(), "status": "REFUSED", "reason": str(exc), "orders_sent": 0, "mode": "LOG_ONLY"}
        code = 0
    except Exception as exc:  # noqa: BLE001 - fail closed, nothing sent
        st = {"checked_utc": now_iso(), "status": "ERROR", "reason": type(exc).__name__ + ":" + str(exc)[:200],
              "orders_sent": 0, "mode": "LOG_ONLY"}
        code = 1
    write_json(ROOT / "status.json", st)
    print(json.dumps({k: st.get(k) for k in ("status", "reason", "mode", "orders_sent", "candidates", "would_send", "portal_switch",
                                             "guard", "equity", "currency")}, default=str))
    return code


if __name__ == "__main__":
    sys.exit(main())
