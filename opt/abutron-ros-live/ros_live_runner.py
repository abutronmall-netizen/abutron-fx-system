#!/usr/bin/env python3
"""ABUTRON Research OS lineup on the LIVE accounts (JustMarkets 3304 cent / Ultima 9516) - one instance per account (ROS_ACCT=JM|UM).

David Walker 11 Dec 2026 03:50 SAST: "RESEARCH OS MUST ALSO TRADE ALL DEMO AND LIVE ACCOUNTS IF TRADING IS ENABLE IN THE PORTAL".
Generalises /opt/abutron-jm-ros-3304/jm_ros_runner.py (same plans/logic, imported read-only from ic_demo_runner.py).

Portal gate, re-read EVERY pass (same rule as abutron-tg-copier acct_switch for UM/JM): CRM apex_trade_controls desired_enabled=1 AND
effective_enabled=1, plus the EA's ABXVP_ENABLE_V1.txt (written by the copier from the same switch) without ABXVP_KILL_V1.txt.
Anything else (OFF, row missing, unreadable) = OFF: nothing is sent.

Orders go only through the EA's ABXROS channel (own magic 731306, cap 3, max lot 0.10, OPEN/CANCEL only). If the EA does not publish a
fresh ABXROS_STATE_V1.txt (old EA without the channel) the decision is logged as EA_NO_ROS_CHANNEL and nothing is written.
Auto lot (David Walker 11 Dec 2026 04:28 SAST): lot = floor_to_step(equity_usd x 5 % / (stop distance x USD per lot per 1.00)), equity
in USD (USC/100; EUR x live IC EURUSD mid). Min lot only when its stop risk <= 5 % (the budget); otherwise HOLD (never oversize).
Never writes the CRM, never closes or modifies a position. Kill file: <ROOT>/ROS_KILL (and legacy JM_ROS_KILL).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import sqlite3
import sys
import time
import uuid
from decimal import Decimal as D, ROUND_FLOOR
from pathlib import Path

PROFILES = {
    "JM": dict(cid="8fc2da24c2eca29ff1c759a6ea210c55", suffix="3304", broker="JustMarkets", servers={"JustMarkets-LIVE7"},
               bind="ABXJM_TRADE_BIND_V1", currency="USC", allow="/etc/abutron/justmarkets-live-trading.allow",
               minlot_cap=5.0, label="JM_LIVE_3304", copier_magic=731304, usd_per_ccy=0.01, btc=True),
    "UM": dict(cid="f5cc65f382154bf915ffcfd3238c1c60", suffix="9516", broker="Ultima Markets",
               servers={"UltimaMarkets-Live", "UltimaMarkets-Live 1", "UltimaMarkets-Live 2"},
               bind="ABXUM_TRADE_BIND_V1", currency="EUR", allow="/etc/abutron/ultima-live-trading.allow",
               minlot_cap=5.0, label="UM_LIVE_9516", copier_magic=0, usd_per_ccy=None, btc=False),
}
ACCT = os.environ.get("ROS_ACCT", "JM").strip().upper()
P = PROFILES.get(ACCT, {})
SYM = "XAUUSD"            # EA canonical name
RUNNER_SYM = "XAUUSD.r"   # ic_demo_runner / research plan name
# AF-jm-btc (David 12 Dec 2026 01:24 SAST approved BTC on JM live 3304): BTCUSD through the same ABXROS channel. JM only (profile btc=True);
# the EA resolves the terminal's BTC symbol (e.g. BTCUSD.c) and publishes SPEC/TICK/MPL BTCUSD + BTC_SYMBOL in ABXROS_STATE_V1.txt.
# Ultima (btc=False) is unchanged. Sizing, 85% confidence floor, ladder/risk caps and MAX_OPEN apply exactly as for gold.
BTC = "BTCUSD"
RSYM = {"XAUUSD.r": SYM, "BTCUSD": BTC}   # Research OS runner symbol -> EA canonical symbol
STATE_MAX_AGE_S = 30
REQ_TTL = 60
IC_RUNNER_DIR = os.environ.get("ROS_IC_RUNNER_DIR", "/opt/abutron-ic-demo-trading")
CID = os.environ.get("ABUTRON_IC_CID", "")
ROOT = Path(os.environ.get("ABUTRON_DATA_ROOT", "/var/lib/abutron-ros-live-unset"))
FILES = Path(os.environ.get("ROS_FILES_DIR", "/var/lib/private/abutron-client-mt5-%s/terminal/MQL5/Files" % CID))
FX_QUOTES = Path(os.environ.get("ROS_FX_QUOTES_FILE",
                 "/var/lib/private/abutron-client-mt5-76baf42396b16a12b3887a0b004886d6/terminal/MQL5/Files/ABUTRON_IC_QUOTES_V1.txt"))
FX_MAX_AGE_S = 600
CRM_DB = os.environ.get("ROS_CRM_DB", "/var/lib/apex-signup/accounts.sqlite3")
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


def usd_per_ccy():
    """USD value of 1 unit of the account currency -> (rate, source). David Walker 11 Dec 2026 04:28 SAST: size on equity in USD;
    cent accounts 100 USC = 1 USD; EUR at the live IC EURUSD mid. EUR without a fresh quote -> 1.0 (understates the EUR equity in
    USD, so the lot can only come out smaller - never oversize)."""
    if P.get("usd_per_ccy"):
        return float(P["usd_per_ccy"]), "FIXED_%s" % P["currency"]
    try:
        if time.time() - FX_QUOTES.stat().st_mtime > FX_MAX_AGE_S:
            return 1.0, "EURUSD_STALE_FALLBACK_1.0"
        for ln in FX_QUOTES.read_text(errors="replace").splitlines():
            r = ln.split("\t")
            if len(r) >= 5 and r[0] == "EURUSD":
                bid, ask = float(r[3]), float(r[4])
                if 0.5 < bid <= ask < 2.5:
                    return round((bid + ask) / 2.0, 5), "IC_EURUSD_MID"
    except (OSError, ValueError):
        pass
    return 1.0, "EURUSD_MISSING_FALLBACK_1.0"


def mode():
    m = os.environ.get("ROS_MODE", "LOG_ONLY").strip().upper()
    return m if m in ("LOG_ONLY", "LIVE_GATED") else "LOG_ONLY"


# ---------------------------------------------------------------- guards
def check_identity():
    if not P:
        raise Refuse("ROS_ACCT_UNKNOWN")
    if CID != P["cid"]:
        raise Refuse("CID_NOT_PINNED_" + ACCT)
    if str(ROOT).rstrip("/") in FORBIDDEN_ROOTS:
        raise Refuse("DATA_ROOT_IS_AN_IC_RUNNER")
    try:
        ok = CID in [x.strip() for x in Path(os.environ.get("ROS_ALLOW_FILE", P["allow"])).read_text().splitlines() if x.strip() and not x.strip().startswith("#")]
    except OSError:
        ok = False
    if not ok:
        raise Refuse(ACCT + "_NOT_ALLOWLISTED")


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
    if broker != P["broker"] or env != "LIVE" or server not in P["servers"]:
        raise Refuse("CRM_NOT_%s_LIVE" % ACCT)
    if not str(ref or "").endswith(P["suffix"]):
        raise Refuse("CRM_LOGIN_SUFFIX_MISMATCH")
    if status != "CONNECTED" or not binding or owner != "approved":
        raise Refuse("CRM_NOT_CONNECTED:" + str(status))
    return str(ref), str(server), {"desired_enabled": (sw[0] if sw else None), "effective_enabled": (sw[1] if sw else None),
                                   "last_error": (sw[2] if sw else None)}


def read_bind(login, server):
    try:
        ln = (FILES / (P["bind"] + ".txt")).read_text(errors="strict").splitlines()
    except (OSError, UnicodeError):
        raise Refuse("EA_BIND_MISSING")
    if len(ln) < 5 or ln[0].strip() != P["bind"] or ln[1].strip() != CID or ln[2].strip() != login \
            or ln[3].strip().lower() != server.lower() or ln[4].strip() != "LIVE":
        raise Refuse("EA_BIND_MISMATCH")


def _rows(name, schema):
    try:
        ln = (FILES / name).read_text(errors="strict").splitlines()
    except (OSError, UnicodeError):
        return None, "MISSING"
    if len(ln) < 5 or ln[0] != schema or ln[1] != CID or not ln[-1].startswith("END\t"):
        return None, "HEADER"
    if int(ln[-1].split("\t")[1]) != len(ln) - 5:
        return None, "COUNT"
    gmt, off = int(ln[2]), int(round(int(ln[3]) / 1800.0)) * 1800
    age = time.time() - gmt
    if not -5 <= age <= STATE_MAX_AGE_S:
        return None, "STALE:%d" % age
    return (gmt, off, [x.split("\t") for x in ln[4:-1]]), ""


def _pos(rows, magic):
    out = []
    for r in rows:
        if r[0] == "POS" and len(r) >= 10:
            out.append(dict(ticket=int(r[1]), sym=r[2], side=("BUY" if r[3] == "0" else "SELL"), price=float(r[4]), sl=float(r[5]),
                            tp=float(r[6]), volume=float(r[7]), magic=magic, pos=str(r[9])))
        elif r[0] == "ORD" and len(r) >= 9:   # pending: counts as open slot / exposure
            side = "BUY" if r[3] in ("2", "4") else "SELL"
            out.append(dict(ticket=int(r[1]), sym=r[2], side=side, price=float(r[4]), sl=float(r[5]), tp=float(r[6]),
                            volume=float(r[7]), magic=magic, pos="pending"))
    return out


def read_state(server):
    st, why = _rows("ABXVP_STATE_V1.txt", "ABXVP_STATE_V1")
    if st is None:
        raise Refuse("EA_STATE_" + why)
    gmt, off, rows = st
    kv = {r[0]: r[1] for r in rows if len(r) == 2}
    if kv.get("GUARD") != "OK":
        raise Refuse("EA_GUARD_" + str(kv.get("GUARD")))
    if (kv.get("SERVER") or "").lower() != server.lower() or kv.get("TRADE_MODE") != "LIVE":
        raise Refuse("ACCOUNT_NOT_%s_LIVE" % ACCT)
    if (kv.get("CURRENCY") or "").upper() != P["currency"]:
        raise Refuse("ACCOUNT_NOT_" + P["currency"])
    spec = tick = None
    for r in rows:
        if r[0] == "SPEC" and len(r) == 13 and r[1] == SYM:
            spec = r
        elif r[0] == "TICK" and len(r) >= 5 and r[1] == SYM:
            tick = r
    if not spec:
        raise Refuse("EA_SPEC_MISSING_XAUUSD")
    cs = float(spec[5])
    fx, fx_src = usd_per_ccy()
    if tick:   # EA tick value is in account currency (USC on JM) -> USD
        ts, tv, tv_note = float(tick[2]), float(tick[3]) * fx, "EA_TICK_x_%g_USD_PER_%s" % (fx, P["currency"])
    else:      # UM1.00 EA publishes no TICK row: XAUUSD is quoted in USD -> loss per 1.00 lot per 1.00 price = contract size USD
        ts, tv, tv_note = float(spec[12]), float(spec[12]) * cs, "CONTRACT_SIZE_USD"
    s = dict(symbol=SYM, digits=int(spec[2]), bid=float(spec[3]), ask=float(spec[4]), contract_size=cs,
             stops_level=int(spec[6]), freeze_level=int(spec[7]), volume_min=float(spec[8]), volume_step=float(spec[9]),
             volume_max=float(spec[10]), filling=int(spec[11]), point=float(spec[12]), tick_size=ts,
             tick_value_loss=tv, tick_value_profit=tv, tick_time_server=gmt + off, trade_mode=4, tick_value_source=tv_note)
    if not (s["bid"] > 0 and s["ask"] >= s["bid"] and s["tick_size"] > 0 and s["tick_value_loss"] > 0 and s["volume_min"] > 0):
        raise Refuse("EA_SPEC_INVALID")
    mplv = next((float(r[2]) for r in rows if r[0] == "MPL" and len(r) == 3 and r[1] == SYM), None)
    fm = float(kv["FREE_MARGIN"]) if kv.get("FREE_MARGIN") else None
    return dict(gmt=gmt, offset=off, equity=float(kv["EQUITY"]), balance=float(kv["BALANCE"]), fx=fx, fx_source=fx_src, mpl=mplv, free_margin=fm,
                equity_usd=round(float(kv["EQUITY"]) * fx, 4),
                enabled_flag=kv.get("ENABLED") == "1", killed_flag=kv.get("KILLED") == "1",
                algo=(kv.get("TERM_TRADE_ALLOWED"), kv.get("ACCT_TRADE_EXPERT")), spec=s,
                copier_positions=_pos(rows, P["copier_magic"] or -1))


def read_btc(fx):
    """BTCUSD spec from the EA's ABXROS state rows. Returns (dict(spec, mpl, terminal_symbol) | None, why)."""
    if not P.get("btc"):
        return None, "BTC_OFF_FOR_" + ACCT
    st, why = _rows("ABXROS_STATE_V1.txt", "ABXROS_STATE_V1")
    if st is None:
        return None, "ROS_STATE_" + why
    gmt, off, rows = st
    spec = next((r for r in rows if r[0] == "SPEC" and len(r) == 13 and r[1] == BTC), None)
    tick = next((r for r in rows if r[0] == "TICK" and len(r) >= 5 and r[1] == BTC), None)
    if not spec or not tick:
        return None, "EA_NO_BTC_SPEC"
    try:
        s = dict(symbol=BTC, digits=int(spec[2]), bid=float(spec[3]), ask=float(spec[4]), contract_size=float(spec[5]),
                 stops_level=int(spec[6]), freeze_level=int(spec[7]), volume_min=float(spec[8]), volume_step=float(spec[9]),
                 volume_max=float(spec[10]), filling=int(spec[11]), point=float(spec[12]), tick_size=float(tick[2]),
                 tick_value_loss=float(tick[3]) * fx, tick_value_profit=float(tick[3]) * fx, tick_time_server=gmt + off, trade_mode=4,
                 tick_value_source="EA_TICK_x_%g_USD_PER_%s" % (fx, P["currency"]))
    except ValueError:
        return None, "EA_BTC_SPEC_UNPARSEABLE"
    if not (s["bid"] > 0 and s["ask"] >= s["bid"] and s["tick_size"] > 0 and s["tick_value_loss"] > 0 and s["volume_min"] > 0):
        return None, "EA_BTC_SPEC_INVALID"
    mplv = next((float(r[2]) for r in rows if r[0] == "MPL" and len(r) == 3 and r[1] == BTC), None)
    tsym = next((r[1] for r in rows if len(r) == 2 and r[0] == "BTC_SYMBOL"), None)
    return dict(spec=s, mpl=mplv, terminal_symbol=tsym), ""


def read_ros_channel(magic):
    """The EA's ABXROS channel: (positions+pendings list, info). positions None = no usable channel."""
    st, why = _rows("ABXROS_STATE_V1.txt", "ABXROS_STATE_V1")
    if st is None:
        return None, {"channel": "EA_NO_ROS_CHANNEL", "why": why}
    gmt, off, rows = st
    kv = {r[0]: r[1] for r in rows if len(r) == 2}
    if kv.get("ROS_MAGIC") != str(magic):
        return None, {"channel": "EA_ROS_MAGIC_MISMATCH", "why": kv.get("ROS_MAGIC")}
    return _pos(rows, magic), {"channel": "OK", "ea_enabled": kv.get("ENABLED") == "1", "max_open": kv.get("MAX_OPEN")}


def scalper_open():
    """JM only: open positions of the EA's range scalper (magic 731305); 0 when the module is off/absent on UM."""
    if ACCT != "JM":
        return 0
    try:
        ln = (FILES / "ABXRS_STATE_V1.txt").read_text(errors="replace").splitlines()
        if ln[0] != "ABXRS_STATE_V1" or time.time() - int(ln[1]) > 120:
            return None
        kv = dict(x.split("\t", 1) for x in ln[2:] if "\t" in x)
        return int(kv.get("OPEN", "x"))
    except (OSError, ValueError, IndexError):
        return None


def switch_state(sw):
    crm_on = sw.get("desired_enabled") == 1 and sw.get("effective_enabled") == 1
    flag = (FILES / "ABXVP_ENABLE_V1.txt").exists() and not (FILES / "ABXVP_KILL_V1.txt").exists()
    return {"crm_desired": sw.get("desired_enabled"), "crm_effective": sw.get("effective_enabled"),
            "ea_enable_flag": flag, "on": bool(crm_on and flag)}


# ---------------------------------------------------------------- sizing (USD: equity_usd and loss per lot in USD)
def size(equity, price, stop, spec, risk_pct, minlot_max_pct, max_lot, floor=False):
    lpl = abs(float(price) - float(stop)) / spec["tick_size"] * spec["tick_value_loss"]
    if not lpl > 0:
        return None, {"reason": "LOSS_PER_LOT_INVALID"}
    step, vmin = D(str(spec["volume_step"])), float(spec["volume_min"])
    vmax = min(float(spec["volume_max"]), max_lot)
    vol = float((D(str(equity * risk_pct / 100.0 / lpl)) / step).to_integral_value(rounding=ROUND_FLOOR) * step)
    vol = min(vol, float((D(str(vmax)) / step).to_integral_value(rounding=ROUND_FLOOR) * step))
    mr = vmin * lpl
    info = {"stop_dist": round(abs(float(price) - float(stop)), 2), "usd_per_lot_at_stop": round(lpl, 4),
            "minlot": vmin, "minlot_risk_usd": round(mr, 4), "budget_usd": round(equity * risk_pct / 100.0, 4), "minlot_risk_pct": round(mr * 100.0 / equity, 2),
            "risk_target_pct": risk_pct, "minlot_max_pct": minlot_max_pct}
    if vol + 1e-9 < vmin:
        if mr <= equity * minlot_max_pct / 100.0 + 1e-9:
            vol = vmin
            info["minlot_used"] = True
        elif floor:
            fcap = min(fenv("ROS_MINLOT_FLOOR_MAX_RISK_PCT", 100.0), 100.0)
            if mr > equity * fcap / 100.0 + 1e-9:
                return None, dict(info, reason="%s_FLOOR_MINLOT_RISK_%.0fPCT_ABOVE_%gPCT" % (ACCT, mr * 100.0 / equity, fcap),
                                  would_volume=vmin, would_risk_usd=round(mr, 4), would_risk_pct=round(mr * 100.0 / equity, 2))
            vol = vmin
            info.update(minlot_used=True, minlot_floor=True)
        else:
            return None, dict(info, reason="%s_MINLOT_RISK_ABOVE_%gPCT" % (ACCT, minlot_max_pct), would_volume=vmin,
                              would_risk_usd=round(mr, 4), would_risk_pct=round(mr * 100.0 / equity, 2))
    return vol, dict(info, volume=vol, risk=round(vol * lpl, 4), risk_pct=round(vol * lpl * 100.0 / equity, 2))


def ladder_size(equity, price, stop, spec, max_lot):
    """EQUITY LADDER (David Walker 11 Dec 2026 05:31 SAST, pt629u; ROS_LOT_LADDER=1): lot = equity step band lot (0.01 <200, 0.02 <1000, 0.03 <5000, 0.05 <10000, 0.10 above), one order, clamped to the broker max.
    Stop risk of the trade must be <= 100 % of equity (else HOLD). equity = equity_usd (USC/100, EUR x live EURUSD, stale -> 1.0)."""
    if "/opt/abutron-lot-ladder" not in sys.path:
        sys.path.insert(0, "/opt/abutron-lot-ladder")
    import lot_ladder as LL
    lpl = abs(float(price) - float(stop)) / spec["tick_size"] * spec["tick_value_loss"]
    if not lpl > 0:
        return None, {"reason": "LOSS_PER_LOT_INVALID"}
    vmin, step = float(spec["volume_min"]), float(spec["volume_step"])
    vmax = min(float(spec["volume_max"]), max_lot)
    vol = LL.ladder_lot(equity, vmin, step, vmax)
    risk = vol * lpl
    info = {"stop_dist": round(abs(float(price) - float(stop)), 2), "usd_per_lot_at_stop": round(lpl, 4), "ladder": True, "ladder_lot_unclamped": LL.ladder_lot(equity, vmin, step, 1e9),
            "volume": vol, "risk": round(risk, 4), "risk_pct": round(risk * 100.0 / equity, 2) if equity > 0 else None}
    if not equity > 0 or risk > equity + 1e-9:
        return None, dict(info, reason="%s_LADDER_STOP_RISK_%.0fPCT_ABOVE_100PCT" % (ACCT, risk * 100.0 / equity if equity > 0 else 999), would_volume=vol, would_risk_usd=round(risk, 4))
    return vol, info


def open_risk(positions, specs, rs_open, rs_max):
    tot = 0.0
    for p in positions:
        spec = specs.get(p["sym"])
        if not p["sl"] > 0 or spec is None:
            return None
        tot += abs(p["price"] - p["sl"]) / spec["tick_size"] * spec["tick_value_loss"] * p["volume"]
    if rs_open is None:
        return None
    return tot + rs_open * rs_max


def send_request(login, server, cand, vol, otype, price, magic, sym=SYM, digits=2):
    uid, gid = FILES.stat().st_uid, FILES.stat().st_gid
    if uid == 0:
        raise Refuse("TERMINAL_FILES_OWNER_UNEXPECTED")
    rid = uuid.uuid4().hex
    oexp = int(time.time()) + int(fenv("ROS_LIMIT_TTL_S", 1800))
    body = "\r\n".join(["ABXROS_ORDER_REQ_V1", rid, CID, login, server, "OPEN", sym, cand["direction"], otype, "%.2f" % vol,
                        "%.*f" % (digits, price), "%.*f" % (digits, cand["stop_loss"]), "%.*f" % (digits, cand["take_profit"]), "0", str(int(time.time()) + REQ_TTL),
                        str(oexp), "R", "END"]) + "\r\n"
    tmp = FILES / ("ABXROS_ORDER_TMP_" + rid + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(body); fh.flush(); os.fsync(fh.fileno())
    os.chown(tmp, uid, gid)
    os.replace(tmp, FILES / ("ABXROS_ORDER_REQ_V1_" + rid + ".txt"))
    ack, dl = None, time.time() + fenv("ROS_ACK_WAIT_S", 12)
    while time.time() < dl:
        p = FILES / ("ABXROS_ORDER_ACK_V1_" + rid + ".txt")
        if p.exists():
            x = p.read_text(errors="replace").replace("\r", "").split("\n")
            if len(x) >= 10 and x[0] == "ABXROS_ORDER_ACK_V1" and x[1] == rid:
                ack = dict(status=x[2], reason=x[3], retcode=x[4], order=x[5], deal=x[6], price=x[7], vol=x[8], t=x[9])
                break
        time.sleep(0.5)
    return rid, ack


# ---------------------------------------------------------------- one pass
def load_ic_runner():
    if IC_RUNNER_DIR not in sys.path:
        sys.path.insert(0, IC_RUNNER_DIR)
    import ic_demo_runner as R
    if str(R.ROOT) != str(ROOT) or R.CID != CID:
        raise Refuse("IC_RUNNER_ENV_MISMATCH")
    return R


def killed():
    return (ROOT / "ROS_KILL").exists() or (ROOT / "JM_ROS_KILL").exists()


def run_pass():
    check_identity()
    login, server, sw = crm()
    read_bind(login, server)
    a = read_state(server)
    md = mode()
    st = {"checked_utc": now_iso(), "acct": ACCT, "mode": md, "guard": "PASS_%s_LIVE_%s" % (ACCT, P["suffix"]),
          "balance": a["balance"], "equity": a["equity"], "currency": P["currency"], "equity_usd": a["equity_usd"],
          "usd_per_ccy": a["fx"], "fx_source": a["fx_source"], "algo_trading": a["algo"],
          "copier_positions": len(a["copier_positions"]), "orders_sent": 0,
          "tick_value_source": a["spec"]["tick_value_source"]}
    sws = switch_state(sw)
    st["portal_switch"] = sws
    magic = int(os.environ.get("ROS_MAGIC", "731306"))
    ros_pos, ch = read_ros_channel(magic)
    st["ros_channel"] = ch
    risk_pct = min(fenv("ROS_RISK_PCT", 5.0), 5.0)
    minlot_max = min(fenv("ROS_MINLOT_MAX_PCT", P["minlot_cap"]), P["minlot_cap"])
    max_open = min(int(fenv("ROS_MAX_OPEN", 3)), 3)
    cap_pct = fenv("ROS_ACCOUNT_OPEN_RISK_MAX_PCT", 20.0)
    max_lot = min(fenv("ROS_MAX_LOT", 0.10), 0.10)
    floor = os.environ.get("ROS_MINLOT_FLOOR", "0").strip() == "1"   # David Walker 11 Dec 2026 04:32 SAST
    ladder = os.environ.get("ROS_LOT_LADDER", "0").strip() == "1"    # David Walker 11 Dec 2026 05:31 SAST: equity ladder (kill switch ROS_LOT_LADDER=0)
    if ladder:
        max_lot = fenv("ROS_LADDER_MAX_LOT", 100.0)                   # broker max (spec volume_max) governs
        cap_pct = fenv("ROS_LADDER_OPEN_RISK_MAX_PCT", 100.0)         # total open stop risk <= 100 % of equity (replaces the 20 % rule)
    st["limits"] = {"risk_pct": risk_pct, "minlot_max_pct": minlot_max, "max_open": max_open, "max_lot": max_lot,
                    "open_risk_cap_pct": cap_pct, "minlot_floor": floor, "lot_ladder": ladder}
    # standing decision for this pass (what any candidate would hit first)
    if not sws["on"]:
        st["decision"] = "SKIP_PORTAL_SWITCH_OFF"
    elif md != "LIVE_GATED":
        st["decision"] = "LOG_ONLY"
    elif ros_pos is None:
        st["decision"] = "BLOCKED_" + ch["channel"]
    else:
        st["decision"] = "TRADE_WHEN_SIGNAL"
    R = load_ic_runner()
    try:
        st["ic_runner_sha256"] = hashlib.sha256(Path(R.__file__).read_bytes()).hexdigest()[:16]
    except OSError:
        pass
    own = list(ros_pos or [])
    btc, btc_why = read_btc(a["fx"])
    specs = {SYM: a["spec"]}
    mpls = {SYM: a["mpl"]}
    if btc:
        specs[BTC] = btc["spec"]
        mpls[BTC] = btc["mpl"]
    st["btc"] = {"enabled_for_account": bool(P.get("btc")), "spec_published": bool(btc), "why": btc_why or "OK",
                 "terminal_symbol": (btc or {}).get("terminal_symbol")}
    acct = {"specs": dict(specs), "offset": a["offset"], "magic": magic, "positions": list(a["copier_positions"]) + own,
            "equity": a["equity_usd"]}
    cands, info = R.ros_candidates(acct, {}, set(specs))
    st["research_os"] = info
    st["candidates"] = len(cands)
    eu = a["equity_usd"]
    st["minlot_probe"] = {"risk_budget_usd": round(eu * risk_pct / 100.0, 4), "minlot_cap_usd": round(eu * minlot_max / 100.0, 4),
                          "usd_per_price_at_minlot": round(a["spec"]["volume_min"] * a["spec"]["tick_value_loss"] / a["spec"]["tick_size"], 4),
                          "max_stop_dist_at_minlot": round(eu * minlot_max / 100.0 /
                                                           (a["spec"]["volume_min"] * a["spec"]["tick_value_loss"] / a["spec"]["tick_size"]), 2)}
    rs_open = scalper_open()
    st["scalper_open"] = rs_open
    batch = []
    for cand in cands:
        canon = RSYM.get(cand["symbol"], SYM)
        spec, mplv = specs[canon], mpls.get(canon)
        rec = dict(candidate_id=cand["candidate_id"], symbol=canon, side=cand["direction"], price=cand["price"],
                   stop_loss=cand["stop_loss"], take_profit=cand["take_profit"], trigger=cand.get("macross_entry_trigger"),
                   source="research_os", account=P["label"], magic=magic, mode=md, portal_switch=sws, ros_channel=ch,
                   research_os={k: cand.get(k) for k in ("ros_plan_id", "ros_episode_id", "ros_confidence", "ros_scan_at",
                                                         "ros_entry_zone", "ros_plan_entry", "rc_strategy_id", "plan_source")})
        pg = R._rc_portfolio_gate(cand, acct, [], batch)
        if pg:
            R._dlog(dict(rec, decision="HOLD", reason=pg["reason"], portfolio_gate=pg)); continue
        own_open = len(own) + len(batch)
        if own_open >= max_open:
            R._dlog(dict(rec, decision="HOLD", reason="%s_MAX_OPEN_%d" % (ACCT, max_open))); continue
        vol, sz = (ladder_size(eu, cand["price"], cand["stop_loss"], spec, max_lot) if ladder else size(eu, cand["price"], cand["stop_loss"], spec, risk_pct, minlot_max, max_lot, floor=floor))
        rec["sizing"] = sz
        if vol is None:
            R._dlog(dict(rec, decision="HOLD", reason=sz["reason"])); continue
        orisk = open_risk(a["copier_positions"] + own, specs, rs_open, fenv("ROS_SCALPER_RISK_PER_POS", 9.0) * a["fx"])
        if orisk is None:
            R._dlog(dict(rec, decision="HOLD", reason="%s_ACCOUNT_OPEN_RISK_UNPROVEN" % ACCT)); continue
        orisk += sum(b["risk"] for b in batch)
        first = not own and not batch
        if sz.get("minlot_floor") or sz.get("ladder"):
            # margin: min lot needs MPL x min lot <= 50 % of free margin (both in account currency)
            need = (mplv or 0) * vol
            if not mplv or a["free_margin"] is None or need > a["free_margin"] * 0.5 + 1e-9:
                R._dlog(dict(rec, decision="HOLD", reason="%s_FLOOR_MARGIN_ABOVE_50PCT_FREE" % ACCT,
                             margin={"needed": round(need, 2), "free": a["free_margin"], "mpl": mplv})); continue
            big = [p for p in own if p["sl"] > 0 and p["sym"] in specs and abs(p["price"] - p["sl"]) / specs[p["sym"]]["tick_size"] * specs[p["sym"]]["tick_value_loss"]
                   * p["volume"] > eu * 0.20]
            if (not sz.get("ladder")) and (big or any(b["risk"] > eu * 0.20 for b in batch)):
                R._dlog(dict(rec, decision="HOLD", reason="%s_FLOOR_BLOCKED_OPEN_TRADE_STOP_RISK_OVER_20PCT" % ACCT)); continue
            rec["ladder" if sz.get("ladder") else "minlot_floor"] = {"real_risk_pct": sz["risk_pct"], "risk_usd": sz["risk"], "margin_needed": round(need, 2),
                                   "margin_free": a["free_margin"], "first_position": first}
        rec["account_open_risk"] = {"open_usd": round(orisk, 4), "new_usd": sz["risk"], "cap_pct": cap_pct,
                                    "cap_usd": round(eu * cap_pct / 100.0, 4)}
        if orisk + sz["risk"] > eu * cap_pct / 100.0 + 1e-9 and not (sz.get("minlot_floor") and first):
            R._dlog(dict(rec, decision="HOLD", reason="%s_ACCOUNT_OPEN_RISK_CAP_%gPCT" % (ACCT, cap_pct))); continue
        if killed():
            R._dlog(dict(rec, decision="HOLD", reason="ROS_KILL")); continue
        if not sws["on"]:
            # not marked acted: if David switches the portal ON while the plan is still valid it can still enter
            R._dlog(dict(rec, decision="HOLD", reason="PORTAL_SWITCH_OFF_NOT_SENT")); continue
        if md != "LIVE_GATED":
            R._mark(None, cand, "RESERVED")
            batch.append({"sym": cand["symbol"], "side": cand["direction"], "risk": sz["risk"]})
            R._dlog(dict(rec, decision="WOULD_SEND", reason="LOG_ONLY_NOT_SENT")); continue
        if ros_pos is None or not ch.get("ea_enabled"):
            R._dlog(dict(rec, decision="HOLD", reason="EA_NO_ROS_CHANNEL" if ros_pos is None else "EA_ROS_NOT_ENABLED")); continue
        lim = cand.get("rc_limit") if isinstance(cand.get("rc_limit"), (int, float)) else None
        otype, px = ("LIMIT", float(lim)) if lim else ("MARKET", float(cand["price"]))
        R._mark(None, cand, "RESERVED")
        batch.append({"sym": cand["symbol"], "side": cand["direction"], "risk": sz["risk"]})
        if rec.get("minlot_floor"):
            R.jlog("floor_trades.jsonl", dict(candidate_id=cand["candidate_id"], side=cand["direction"], stop_dist=sz["stop_dist"],
                                              account=P["label"], **rec["minlot_floor"]))
        if rec.get("ladder"):
            R.jlog("ladder_trades.jsonl", dict(candidate_id=cand["candidate_id"], side=cand["direction"], stop_dist=sz["stop_dist"], account=P["label"], volume=vol,
                                               ladder_lot_unclamped=sz.get("ladder_lot_unclamped"), equity_usd=round(eu, 4), **rec["ladder"]))
        rid, ack = send_request(login, server, cand, vol, otype, px, magic, canon, int(spec["digits"]))
        st["orders_sent"] += 1
        R._dlog(dict(rec, decision="SENT", request_id=rid, ack=ack, order_type=otype))
        if ack and ack.get("status") == "REJECTED" and ack.get("reason") == "MAX_OPEN_3" and R._mo3_on():
            R._mo3_release(cand["ros_key"], cand.get("ros_scan_at"), rid)
    st["would_send"] = len(batch) - st["orders_sent"]
    return st


def main():
    ROOT.mkdir(parents=True, exist_ok=True)
    try:
        st = run_pass(); st["status"] = "OK"; code = 0
    except Refuse as exc:
        st = {"checked_utc": now_iso(), "acct": ACCT, "status": "REFUSED", "reason": str(exc), "orders_sent": 0, "mode": mode(),
              "decision": "SKIP_REFUSED"}
        code = 0
    except Exception as exc:  # noqa: BLE001 - fail closed, nothing sent
        st = {"checked_utc": now_iso(), "acct": ACCT, "status": "ERROR", "reason": type(exc).__name__ + ":" + str(exc)[:200],
              "orders_sent": 0, "mode": mode(), "decision": "SKIP_ERROR"}
        code = 1
    write_json(ROOT / "status.json", st)
    print(json.dumps({k: st.get(k) for k in ("acct", "status", "reason", "mode", "decision", "equity", "equity_usd", "usd_per_ccy", "fx_source", "orders_sent", "candidates", "would_send",
                                             "portal_switch", "ros_channel", "minlot_probe", "guard", "currency")}, default=str))
    return code


if __name__ == "__main__":
    sys.exit(main())
