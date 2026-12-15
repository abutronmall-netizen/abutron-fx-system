#!/usr/bin/python3
"""ABUTRON Ultima LIVE rule guard (David Walker 10 Dec 2026 15:03 SAST: "Do all three, including the Ultima guard").
Enforces David's own rules on MANUAL (and any other) trades on the Ultima live account through the Ultima EA's ABXUG channel.
Rules (day = SAST calendar day; counting starts when enforcement activates):
 1 XAUUSD position > 0.01 lot opened after activation -> close.      2 3rd+ new position of the day -> close.
 3 any gold position without SL -> SL at entry -/+ 5.00 (never move/widen an existing SL, never touch TP).
 4 after the first losing closed trade of the day, or equity <= day-start balance - 8.00 -> locked until 00:00 SAST;
   while locked new positions are closed; equity-cap hit closes open new positions.
 5 positions opened before activation (or before today's 00:00 SAST): only rule 3.
The guard never opens anything. Any read problem -> no action, logged. Kill switch: ULTIMA_GUARD=0 in the env file.
"""
import os, sys, json, time, uuid, math
from pathlib import Path
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
SAST = ZoneInfo("Africa/Johannesburg")
GOLD = ("XAUUSD", "GOLD")
LOT_MAX = 0.01; MAX_TRADES = 2; SL_DIST = 5.00; CAP_EUR = 8.00
PENDING_S = 20; STALE_S = 15

def sast_day(ms): return datetime.fromtimestamp(ms / 1000, SAST).date().isoformat()
def midnight_ms(day):
    d = datetime.fromisoformat(day).replace(tzinfo=SAST)
    return int(d.timestamp() * 1000)
def is_gold(sym): return sym.upper().startswith(GOLD)

def parse_state(text):
    """Parse ABXUG_STATE_V1.txt -> snapshot dict, or raise ValueError."""
    lines = text.replace("\r", "").split("\n")
    if len(lines) < 6 or lines[0] != "ABXUG_STATE_V1": raise ValueError("bad header")
    cid = lines[1]; t_gmt = int(lines[2]); off = int(lines[3])
    body = [l for l in lines[4:] if l != ""]
    if not body or not body[-1].startswith("END\t"): raise ValueError("no END")
    n = int(body[-1].split("\t")[1]); rows = [l.split("\t") for l in body[:-1]]
    if n != len(rows): raise ValueError("line count mismatch")
    kv = {r[0]: r[1] for r in rows if len(r) == 2}
    pos = []; deals = []
    for r in rows:
        if r[0] == "POS":
            if len(r) != 14: raise ValueError("bad POS")
            pos.append(dict(ticket=int(r[1]), sym=r[2], side=r[3], vol=float(r[4]), open=float(r[5]), sl=float(r[6]), tp=float(r[7]),
                            cur=float(r[8]), profit=float(r[9]), magic=int(r[10]), open_ms=int(r[11]), ident=int(r[12]), digits=int(r[13])))
        elif r[0] == "DEAL":
            if len(r) < 14: raise ValueError("bad DEAL")
            deals.append(dict(ticket=int(r[1]), pos_id=int(r[2]), sym=r[3], side=r[4], entry=r[5], vol=float(r[6]), price=float(r[7]),
                              net=float(r[8]) + float(r[9]) + float(r[10]), magic=int(r[11]), time_ms=int(r[12]), comment=r[13] if len(r) > 13 else ""))
    if int(kv.get("NPOS", "-1")) != len(pos): raise ValueError("NPOS mismatch")
    return dict(cid=cid, t_gmt=t_gmt, offset=off, ug_enabled=kv.get("UG_ENABLED") == "1", guard=kv.get("GUARD"),
                connected=kv.get("CONNECTED") == "1", trade_ok=kv.get("TRADE_OK") == "1", history_ok=kv.get("HISTORY") == "OK",
                currency=kv.get("CURRENCY"), equity=float(kv["EQUITY"]), balance=float(kv["BALANCE"]), positions=pos, deals=deals)

def fresh_state(now_ms, balance, mode):
    return dict(mode=mode, day=sast_day(now_ms), activation_ms=now_ms, count_from_ms=now_ms, day_start_balance=balance,
                locked=False, lock_reason=None, lock_ms=None, guard_closed=[], pending={}, logged=[])

def decide(st, snap, now_ms, mode):
    """Pure decision step. Returns (state, actions, events). actions: dict(action, ticket, side, vol, sl, rule, pos)."""
    ev = []; acts = []
    if st is None or st.get("mode") != mode:
        st = fresh_state(now_ms, snap["balance"], mode)
        ev.append(dict(rule="-", action="ACTIVATE", ticket=None, result="mode=%s day_start_balance=%.2f" % (mode, snap["balance"])))
    today = sast_day(now_ms)
    if st["day"] != today:
        st.update(day=today, count_from_ms=max(midnight_ms(today), st["activation_ms"]), day_start_balance=snap["balance"],
                  locked=False, lock_reason=None, lock_ms=None, logged=[])
        ev.append(dict(rule="4", action="DAY_ROLLOVER_UNLOCK", ticket=None, result="day_start_balance=%.2f" % snap["balance"]))
    cf = st["count_from_ms"]
    # new positions of the day (opened >= count_from): from IN deals and from open positions
    opens = {}
    for d in snap["deals"]:
        if d["entry"] == "IN" and d["time_ms"] >= cf:
            opens[d["pos_id"]] = min(opens.get(d["pos_id"], d["time_ms"]), d["time_ms"])
    for p in snap["positions"]:
        if p["open_ms"] >= cf:
            opens[p["ident"]] = min(opens.get(p["ident"], p["open_ms"]), p["open_ms"])
    order = sorted(opens.items(), key=lambda kv: (kv[1], kv[0]))
    idx = {pid: i + 1 for i, (pid, _) in enumerate(order)}
    st["trades_today"] = len(order)
    open_ids = {p["ident"] for p in snap["positions"]}
    # rule 4a: first losing CLOSED trade of the day (positions opened after count_from; guard's own closes excluded)
    if not st["locked"]:
        nets = {}; last = {}
        for d in snap["deals"]:
            if d["entry"] in ("OUT", "INOUT", "OUTBY") and d["pos_id"] in opens and d["pos_id"] not in open_ids and d["pos_id"] not in st["guard_closed"]:
                nets[d["pos_id"]] = nets.get(d["pos_id"], 0.0) + d["net"]; last[d["pos_id"]] = max(last.get(d["pos_id"], 0), d["time_ms"])
        losers = sorted((last[k], k) for k, v in nets.items() if v < -1e-9)
        if losers:
            st.update(locked=True, lock_reason="LOSING_TRADE", lock_ms=losers[0][0])
            ev.append(dict(rule="4", action="LOCK", ticket=losers[0][1], result="first losing closed trade net=%.2f" % nets[losers[0][1]]))
    # rule 4b: equity cap
    cap_hit = snap["equity"] <= st["day_start_balance"] - CAP_EUR + 1e-9
    if cap_hit and st.get("lock_reason") != "EQUITY_CAP":
        was = st["locked"]
        st.update(locked=True, lock_reason="EQUITY_CAP", lock_ms=st["lock_ms"] if was else now_ms)
        ev.append(dict(rule="4", action="LOCK", ticket=None, result="equity %.2f <= day start %.2f - %.2f" % (snap["equity"], st["day_start_balance"], CAP_EUR)))
    for p in snap["positions"]:
        new = p["open_ms"] >= cf
        why = None
        if new:
            if st["locked"] and (st["lock_reason"] == "EQUITY_CAP" or p["open_ms"] >= st["lock_ms"]):
                why = "4-equity-cap" if st["lock_reason"] == "EQUITY_CAP" else "4-day-lock"
            elif is_gold(p["sym"]) and p["vol"] > LOT_MAX + 1e-9:
                why = "1-lot-size"
            elif idx.get(p["ident"], 1) > MAX_TRADES:
                why = "2-max-trades"
        if why:
            acts.append(dict(action="CLOSE", ticket=p["ticket"], side=p["side"], vol=p["vol"], sl=0.0, rule=why, pos=p["ident"])); continue
        if p["sl"] == 0.0:
            if not is_gold(p["sym"]):
                ev.append(dict(rule="3", action="NO_SL_NON_GOLD", ticket=p["ticket"], result="alert_only")); continue
            sl = round(p["open"] - SL_DIST if p["side"] == "BUY" else p["open"] + SL_DIST, p["digits"])
            breached = (p["cur"] <= sl) if p["side"] == "BUY" else (p["cur"] >= sl)
            if breached and new:
                acts.append(dict(action="CLOSE", ticket=p["ticket"], side=p["side"], vol=p["vol"], sl=0.0, rule="3-stop-already-hit", pos=p["ident"]))
            elif breached:
                ev.append(dict(rule="3", action="SL_UNPLACEABLE_PREEXISTING", ticket=p["ticket"], result="price beyond entry-/+5, alert_only"))
            else:
                acts.append(dict(action="SETSL", ticket=p["ticket"], side=p["side"], vol=p["vol"], sl=sl, rule="3-hard-stop", pos=p["ident"]))
    return st, acts, ev

# ------------------------------- runtime -------------------------------
CID = "f5cc65f382154bf915ffcfd3238c1c60"
FILES = Path("/var/lib/private/abutron-client-mt5-%s/terminal/MQL5/Files" % CID)
BIND = FILES / "ABXUM_TRADE_BIND_V1.txt"
VAR = Path(os.environ.get("ULTIMA_GUARD_DIR", "/var/lib/abutron-ultima-guard"))
EVENTS = VAR / "events.jsonl"; STATUS = VAR / "status.json"; STATE = VAR / "state.json"

def now_iso(): return datetime.now(SAST).isoformat(timespec="seconds")
def log(**k):
    k = {"time": now_iso(), **k}
    with open(EVENTS, "a") as f: f.write(json.dumps(k, separators=(",", ":")) + "\n")
def atomic(path, obj):
    tmp = path.with_suffix(".tmp"); tmp.write_text(json.dumps(obj, indent=1)); os.replace(tmp, path)
def owner():
    s = FILES.stat()
    if s.st_uid == 0: raise RuntimeError("terminal files owner unexpected")
    return s.st_uid, s.st_gid
def put_file(name, text):
    uid, gid = owner(); tmp = FILES / (name + ".tmp")
    tmp.write_text(text); os.chown(tmp, uid, gid); os.chmod(tmp, 0o600); os.replace(tmp, FILES / name)
def set_enable(on):
    p = FILES / "ABXUG_ENABLE_V1.txt"
    if on and not p.exists(): put_file("ABXUG_ENABLE_V1.txt", "ABXUG_ENABLE_V1\r\n")
    if not on and p.exists(): p.unlink()
def bind():
    x = BIND.read_text().replace("\r", "").split("\n")
    if x[0] != "ABXUM_TRADE_BIND_V1" or x[1] != CID: raise RuntimeError("bind mismatch")
    return x[2], x[3]          # login, server (never printed)
def send(a):
    rid = uuid.uuid4().hex; login, server = bind()
    body = "\r\n".join(["ABXUG_REQ_V1", rid, CID, login, server, a["action"], str(a["ticket"]), a["side"], "%.2f" % a["vol"],
                        "%.2f" % a["sl"], str(int(time.time()) + 15), "END"]) + "\r\n"
    put_file("ABXUG_REQ_V1_%s.txt" % rid, body); return rid
def read_ack(rid):
    p = FILES / ("ABXUG_ACK_V1_%s.txt" % rid)
    if not p.exists(): return None
    x = p.read_text(errors="replace").replace("\r", "").split("\n")
    if len(x) >= 8 and x[0] == "ABXUG_ACK_V1" and x[1] == rid: return dict(status=x[2], reason=x[3], retcode=x[4])
    return None

def main():
    VAR.mkdir(parents=True, exist_ok=True)
    st = json.loads(STATE.read_text()) if STATE.exists() else None
    last_err = 0
    while True:
        enabled = os.environ.get("ULTIMA_GUARD", "0") == "1"
        mode = os.environ.get("ULTIMA_GUARD_MODE", "log")
        enforce = enabled and mode == "enforce"
        now_ms = int(time.time() * 1000)
        try:
            set_enable(enforce)
        except Exception as e:
            log(rule="-", action="ENABLE_FLAG", ticket=None, result="error:%s" % type(e).__name__)
        if not enabled:
            atomic(STATUS, dict(guard="OFF (ULTIMA_GUARD=0)", last_check=now_iso())); time.sleep(5); continue
        try:
            raw = (FILES / "ABXUG_STATE_V1.txt").read_text()
            snap = parse_state(raw)
            if snap["cid"] != CID: raise ValueError("cid mismatch")
            if abs(time.time() - snap["t_gmt"]) > STALE_S: raise ValueError("snapshot stale %ds" % int(time.time() - snap["t_gmt"]))
            if snap["guard"] != "OK" or not snap["connected"] or not snap["history_ok"]: raise ValueError("terminal not ready guard=%s" % snap["guard"])
            if snap["currency"] != "EUR": raise ValueError("currency")
        except Exception as e:
            if time.time() - last_err > 60:
                log(rule="-", action="READ_ERROR_NO_ACTION", ticket=None, result="%s:%s" % (type(e).__name__, str(e)[:120])); last_err = time.time()
            if st: atomic(STATUS, {**status_of(st, None, mode), "read_error": str(e)[:120]})
            time.sleep(3); continue
        st, acts, ev = decide(st, snap, now_ms, mode)
        for e in ev:
            key = "%s|%s|%s" % (e["action"], e["ticket"], e["rule"])
            if e["action"] in ("NO_SL_NON_GOLD", "SL_UNPLACEABLE_PREEXISTING"):
                if key in st["logged"]: continue
                st["logged"].append(key)
            log(**e)
        # acks of pending requests
        for t, pr in list(st["pending"].items()):
            ack = read_ack(pr["id"])
            if ack:
                log(rule=pr["rule"], action=pr["action"], ticket=int(t), result="%s %s rc=%s" % (ack["status"], ack["reason"], ack["retcode"]))
                if ack["status"] == "CLOSED" and pr["rule"][:1] in ("1", "2"): st["guard_closed"].append(pr["pos"])   # rule-3/4 closes still count as losses
                try: (FILES / ("ABXUG_ACK_V1_%s.txt" % pr["id"])).unlink()
                except OSError: pass
                del st["pending"][t]
            elif now_ms - pr["sent_ms"] > PENDING_S * 1000:
                log(rule=pr["rule"], action=pr["action"], ticket=int(t), result="NO_ACK_TIMEOUT"); del st["pending"][t]
        for a in acts:
            t = str(a["ticket"])
            if t in st["pending"]: continue
            if not enforce:
                key = "WOULD|%s|%s|%s" % (a["action"], t, a["rule"])
                if key not in st["logged"]:
                    st["logged"].append(key)
                    log(rule=a["rule"], action="WOULD_" + a["action"], ticket=a["ticket"], result="log_only vol=%.2f sl=%.2f" % (a["vol"], a["sl"]))
                continue
            if not snap["trade_ok"] or not snap["ug_enabled"]:
                log(rule=a["rule"], action=a["action"], ticket=a["ticket"], result="SKIPPED trade_ok=%s ug_enabled=%s" % (snap["trade_ok"], snap["ug_enabled"])); continue
            try:
                rid = send(a)
                st["pending"][t] = dict(id=rid, action=a["action"], rule=a["rule"], sent_ms=now_ms, pos=a["pos"])
                log(rule=a["rule"], action=a["action"] + "_SENT", ticket=a["ticket"], result="req=%s vol=%.2f sl=%.2f" % (rid[:8], a["vol"], a["sl"]))
            except Exception as e:
                log(rule=a["rule"], action=a["action"], ticket=a["ticket"], result="SEND_ERROR:%s" % type(e).__name__)
        st["logged"] = st["logged"][-500:]; st["guard_closed"] = st["guard_closed"][-500:]
        atomic(STATE, st); atomic(STATUS, status_of(st, snap, mode))
        time.sleep(3)

def status_of(st, snap, mode):
    return dict(mode=mode, enforcing=(mode == "enforce" and os.environ.get("ULTIMA_GUARD") == "1"), locked=st["locked"], lock_reason=st["lock_reason"],
                lock_time=(datetime.fromtimestamp(st["lock_ms"] / 1000, SAST).isoformat(timespec="seconds") if st.get("lock_ms") else None),
                trades_today=st.get("trades_today", 0), max_trades=MAX_TRADES, day=st["day"], day_start_balance=st["day_start_balance"],
                equity_floor=round(st["day_start_balance"] - CAP_EUR, 2),
                activated=datetime.fromtimestamp(st["activation_ms"] / 1000, SAST).isoformat(timespec="seconds"),
                counting_from=datetime.fromtimestamp(st["count_from_ms"] / 1000, SAST).isoformat(timespec="seconds"),
                equity=snap["equity"] if snap else None, balance=snap["balance"] if snap else None,
                open_positions=len(snap["positions"]) if snap else None, pending=len(st["pending"]), last_check=now_iso())

if __name__ == "__main__":
    main()
