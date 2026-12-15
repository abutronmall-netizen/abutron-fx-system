#!/usr/bin/env python3
"""IC Markets DEMO portal confirmation (9310; 9839 added 3 Dec 21:49 SAST) (David 3 Dec 20:56 SAST "fix all of them", item 3).

Mirrors the client's own switch into apex_trade_controls.effective_enabled for ONE connection id
(the allowlisted IC Markets DEMO cid in /etc/abutron/ic-demo-9310.env) and nothing else:
  ON  only if: CRM row is IC Markets / DEMO / CONNECTED, desired=1, cid allowlisted, worker on
               ICMarketsSC-Demo + CONNECTED + fresh, EA export GUARD OK / DEMO / fresh,
               IC runner status.json fresh with guard PASS, owner-risk report reconciles the IC entry.
  OFF (0) on desired=0 or any failure. Never writes desired_enabled, never touches another row,
  never any FP / LIVE account. Compare-and-update under BEGIN IMMEDIATE, audit row like the FP ACK.
"""
import json, os, sqlite3, sys, time
from pathlib import Path

DB = Path("/var/lib/apex-signup/accounts.sqlite3")
ALLOW = Path("/etc/abutron/ic-demo-trading.allow")
STATE = Path(os.environ.get("IC_STATE", "/var/lib/abutron-ic-demo-9310"))
REPORT = Path("/var/lib/abutron-v4-broker-crm-supervisor-6207/customer-wide-risk-evidence.json")
SERVER = "ICMarketsSC-Demo"


def env_cid():
    cid = os.environ.get("IC_CID", "").strip()
    if len(cid) != 32 or not all(c in "0123456789abcdef" for c in cid):
        raise SystemExit("IC_CID_INVALID")
    allow = [x.strip() for x in ALLOW.read_text().splitlines() if x.strip() and not x.startswith("#")]
    if cid not in allow:
        raise SystemExit("IC_CID_NOT_ALLOWLISTED")
    if STATE.name != "abutron-ic-demo-" + os.environ.get("IC_SUFFIX", "9310") or not STATE.is_dir():
        raise SystemExit("IC_STATE_DIR_MISMATCH")
    return cid


def fresh(p, max_age):
    st = p.stat()
    return -3 <= time.time() - st.st_mtime <= max_age


DETAIL = {}


def _risk_detail(mine):
    if len(mine) != 1:
        return {"risk_cause": "OWNER_RISK_ENTRY_MISSING"}
    snap = mine[0].get("snapshot") or {}
    eq, risk, lim = snap.get("equity_usd"), snap.get("open_position_usd_stop_risk"), mine[0].get("open_risk_limit_pct")
    d = {"equity_usd": eq, "open_stop_risk_usd": risk, "open_risk_limit_pct": lim,
         "positions": snap.get("positions_count")}
    try:
        pct = float(risk) * 100.0 / float(eq)
        d["open_risk_pct"] = round(pct, 1)
        d["risk_cause"] = ("OPEN_RISK_ABOVE_LIMIT" if lim is not None and pct > float(lim) else "EXPOSURE_UNPROVEN")
    except (TypeError, ValueError, ZeroDivisionError):
        d["risk_cause"] = "EXPOSURE_UNPROVEN"
    return d


def readiness(cid, row):
    if row is None:
        return "IC_ROW_MISSING"
    owner, broker, env, status, desired, effective, err = row
    if (broker, env) != ("IC Markets", "DEMO"):
        return "IC_ROW_NOT_IC_DEMO"
    if status != "CONNECTED":
        # ic-guard-fix: a broker reconnect (session manager sets CONNECTING) gets its own honest reason
        return "IC_BROKER_RECONNECTING" if status == "CONNECTING" else "IC_NOT_CONNECTED"
    base = Path("/var/lib/private/abutron-client-mt5-" + cid)
    try:
        w = json.loads((base / "worker-health.json").read_text())
        if (w.get("id") != cid or w.get("status") != "CONNECTED" or w.get("heartbeat_fresh") is not True
                or w.get("server") != SERVER or not fresh(base / "worker-health.json", 30)):
            return "IC_WORKER_NOT_CURRENT"
        acc = base / "terminal/MQL5/Files/ABXIC_TRADE_ACCOUNT_V1.txt"
        lines = acc.read_text().splitlines()
        kv = dict(l.split("\t", 1) for l in lines[4:] if l.count("\t") == 1)
        if (lines[0] != "ABXIC_TRADE_ACCOUNT_V1" or lines[1] != cid or not fresh(acc, 30)
                or kv.get("GUARD") != "OK" or kv.get("SERVER") != SERVER or kv.get("TRADE_MODE") != "DEMO"
                or kv.get("TERM_TRADE_ALLOWED") != "1" or kv.get("ACCT_TRADE_EXPERT") != "1"):
            return "IC_EA_EXPORT_NOT_OK"
        st = json.loads((STATE / "status.json").read_text())
        if (not fresh(STATE / "status.json", 120) or st.get("server") != SERVER
                or st.get("status") != "OK" or not str(st.get("guard", "PASS_ICMarketsSC-Demo_DEMO")).startswith("PASS")):
            rs = str(st.get("reason") or "")
            if st.get("status") == "REFUSED" and ("CONNECTING" in rs or "TERMINAL_NOT_CONNECTED" in rs):
                return "IC_BROKER_RECONNECTING"
            return "IC_RUNNER_NOT_OK"
        rep = json.loads(REPORT.read_text())
        if not fresh(REPORT, 90):
            return "IC_OWNER_RISK_REPORT_STALE"
        mine = [c for g in rep.get("owners", {}).values() for c in g.get("connections", [])
                if c.get("id_suffix") == cid[-6:] and c.get("broker") == "IC Markets" and c.get("environment") == "DEMO"]
        if len(mine) != 1 or mine[0].get("current_open_exposure_reconciled") is not True:
            # Same CRM reason string as before (portal compatibility); the plain-words cause goes to confirm-detail.json
            DETAIL.update(_risk_detail(mine))
            return "IC_OWNER_RISK_UNRECONCILED"
    except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        return ("IC_EVIDENCE_" + type(exc).__name__)[:60]
    return None


def main():
    cid = env_cid()
    q = """SELECT a.account_id,a.broker,a.environment,a.status,t.desired_enabled,t.effective_enabled,
           COALESCE(t.last_error,'') FROM apex_mt5_connections a JOIN apex_trade_controls t
           ON t.connection_id=a.id WHERE a.id=?"""
    with sqlite3.connect("file:" + str(DB) + "?mode=ro", uri=True, timeout=8) as ro:
        row = ro.execute(q, (cid,)).fetchone()
        ref = ro.execute("SELECT account_reference FROM apex_mt5_connections WHERE id=?", (cid,)).fetchone()
    if ref is None or not str(ref[0]).endswith(os.environ.get("IC_SUFFIX", "9310")):
        print(json.dumps({"status": "REFUSED", "reason": "IC_SUFFIX_MISMATCH"})); return 2
    if row is None or (row[1], row[2]) != ("IC Markets", "DEMO"):
        print(json.dumps({"status": "REFUSED", "reason": "IC_ROW_NOT_IC_DEMO"})); return 2
    reason = readiness(cid, row) if row[4] == 1 else None
    new = 1 if (row[4] == 1 and reason is None) else 0
    when = int(time.time())
    changed = False
    with sqlite3.connect(str(DB), timeout=9) as db:
        db.execute("PRAGMA busy_timeout=5000")
        db.execute("BEGIN IMMEDIATE")
        cur = db.execute(q, (cid,)).fetchone()
        if cur is None or (cur[1], cur[2]) != ("IC Markets", "DEMO"):
            db.execute("ROLLBACK"); print(json.dumps({"status": "REFUSED", "reason": "IC_ROW_CHANGED"})); return 2
        # ic-guard-fix: the old check labelled every not-CONNECTED row as "switch changed" (even when nothing changed)
        if cur[4] != row[4] or cur[0] != row[0]:
            new, reason = 0, ("IC_SWITCH_CHANGED_DURING_CONFIRM" if cur[4] == 1 else None)
        elif cur[3] != "CONNECTED":
            new, reason = 0, (("IC_BROKER_RECONNECTING" if cur[3] == "CONNECTING" else "IC_NOT_CONNECTED") if cur[4] == 1 else None)
        if cur[4] != 1:
            new = 0
        if new == 0 and cur[4] == 0 and cur[5] == 0:
            db.execute("COMMIT")
            print(json.dumps({"status": "OFF", "changed": False})); return 0
        if (cur[5], cur[6]) != (new, reason or ""):
            db.execute("UPDATE apex_trade_controls SET effective_enabled=?,last_error=?,updated_at=? WHERE connection_id=?",
                       (new, reason, when, cid))
            db.execute("""INSERT INTO apex_trade_control_audit(account_id,connection_id,requested_enabled,outcome,occurred_at)
                          VALUES(?,?,?,?,?)""",
                       (cur[0], cid, cur[4], "IC_DEMO_EFFECTIVE_ON" if new else "IC_DEMO_EFFECTIVE_BLOCKED_OR_OFF", when))
            changed = True
        db.execute("COMMIT")
    try:
        tmp = STATE / ".confirm-detail.json.tmp"
        tmp.write_text(json.dumps(dict(DETAIL, checked_at=when, effective=new, reason=reason)))
        os.replace(tmp, STATE / "confirm-detail.json")
    except OSError:
        pass
    print(json.dumps({"status": "ON" if new else ("OFF" if row[4] == 0 else "BLOCKED"), "reason": reason, "changed": changed}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
