#!/usr/bin/env python3
"""Admin CRM 'Execution & signal health' publisher (read-only).
Reads runner status files, decision logs, the client trade-history export, the CRM switch table
(SQLite opened read-only), Research OS output and systemd state. Writes ONE file:
/var/lib/abutron-unified-decision/ui-health.json (consumed by apex_ui.trading_health).
No broker access, no orders, no switch writes, no secrets, no full account numbers."""
import json, os, sqlite3, subprocess, tempfile, time, datetime as dt
from pathlib import Path

OUT = Path("/var/lib/abutron-unified-decision/ui-health.json")
CACHE = Path("/var/lib/abutron-admin-health/cache.json")
DB = "/var/lib/apex-signup/accounts.sqlite3"
TH_DIR = Path("/var/lib/apex-signup/client-trade-history")
ROS_JSON = Path("/var/lib/abutron-research-os/research-os.json")
ROS_ACT = Path("/var/lib/apex/operator-live/ros-activity.json")
RUNNERS = [
    # label, broker, env, last4, state dir, timer
    ("IC demo A", "IC Markets", "DEMO", "9310", "/var/lib/abutron-ic-demo-9310", "abutron-ic-demo-9310.timer"),
    ("IC demo B", "IC Markets", "DEMO", "9839", "/var/lib/abutron-ic-demo-9839", "abutron-ic-demo-9839.timer"),
    ("JustMarkets live", "JustMarkets", "LIVE", "3304", "/var/lib/abutron-jm-ros-3304", "abutron-jm-ros-3304.timer"),
    ("Ultima live", "Ultima Markets", "LIVE", "9516", "/var/lib/abutron-um-ros-9516", "abutron-um-ros-9516.timer"),
]
NOW = time.time()


def iso(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if ts else None


def parse(s):
    try:
        return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError):
        return None


def age(ts):
    return None if ts is None else int(NOW - ts)


def jload(p):
    try:
        return json.loads(Path(p).read_text())
    except (OSError, ValueError):
        return None


def unit(name):
    try:
        out = subprocess.run(["systemctl", "show", name, "-p", "ActiveState", "-p", "Result"],
                             capture_output=True, text=True, timeout=5).stdout
        d = dict(l.split("=", 1) for l in out.strip().splitlines() if "=" in l)
        return d.get("ActiveState", "unknown"), d.get("Result", "unknown")
    except (OSError, subprocess.SubprocessError):
        return "unknown", "unknown"


def market_closed():
    t = dt.datetime.now(dt.timezone.utc)
    wd, h = t.weekday(), t.hour
    return wd == 5 or (wd == 4 and h >= 22) or (wd == 6 and h < 22)


def scan_decisions(path, cache):
    """24h counts from a runner decision log; cached on size+mtime."""
    try:
        st = os.stat(path)
    except OSError:
        return {"sent_24h": None, "qualified_plans_24h": None, "last_decision_at": None}
    key = "%s|%d|%d" % (path, st.st_size, int(st.st_mtime))
    if key in cache:
        return cache[key]
    sent, qual, last = 0, set(), None
    cutoff = NOW - 86400
    with open(path, "rb") as f:
        if st.st_size > 4_000_000:
            f.seek(st.st_size - 4_000_000)
            f.readline()
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            ts = parse(r.get("ts_utc"))
            if ts is None:
                continue
            last = max(last or 0, ts)
            if ts < cutoff:
                continue
            if r.get("decision") == "SENT":
                sent += 1
            ro = r.get("research_os") or {}
            if (ro.get("ros_confidence") or 0) >= 0.85 and ro.get("ros_plan_id"):
                qual.add(ro["ros_plan_id"])
    res = {"sent_24h": sent, "qualified_plans_24h": len(qual), "qualified_ids": sorted(qual)[-50:],
           "last_decision_at": iso(last)}
    cache[key] = res
    return res


def note_text(err, detail):
    # ic-guard-fix 12 Dec 2026: plain-words reason for the CRM confirm note (IC demos write confirm-detail.json)
    err = str(err or "")
    d = detail or {}
    if err == "IC_OWNER_RISK_UNRECONCILED" and d.get("risk_cause") == "OPEN_RISK_ABOVE_LIMIT":
        return "open trades risk %s%% of equity (limit %s%%), new trades paused until that risk drops" % (
            d.get("open_risk_pct"), d.get("open_risk_limit_pct"))
    return {"IC_OWNER_RISK_UNRECONCILED": "open-trade risk not proven yet",
            "IC_BROKER_RECONNECTING": "broker reconnecting (trading paused until the session is back)",
            "IC_NOT_CONNECTED": "broker session not connected",
            "IC_SWITCH_CHANGED_DURING_CONFIRM": "switch changed during confirmation, re-checking",
            "IC_RUNNER_NOT_OK": "runner not OK", "IC_EA_EXPORT_NOT_OK": "EA export not current",
            "IC_WORKER_NOT_CURRENT": "MT5 worker heartbeat not current",
            "IC_OWNER_RISK_REPORT_STALE": "risk report stale"}.get(err, err or "pending")


def main():
    cache_all = jload(CACHE) or {}
    cache = {k: v for k, v in cache_all.items() if k.split("|")[0] in {r[4] + "/decisions.jsonl" for r in RUNNERS}}
    # CRM switches + trade-history export, mapped by masked last 4 digits
    switches, th = {}, {}
    for p in TH_DIR.glob("*.json"):
        j = jload(p) or {}
        last4 = str(j.get("account_masked") or "")[-4:]
        if last4:
            th[last4] = {"cid": j.get("connection_id"), "positions": len(j.get("positions") or []),
                         "equity": j.get("equity"), "currency": j.get("currency"),
                         "connection_status": j.get("connection_status"),
                         "synced_at": j.get("source_synced_at_utc") or j.get("generated_at_utc")}
    try:
        c = sqlite3.connect("file:%s?mode=ro" % DB, uri=True, timeout=3)
        for cid, desired, eff, upd, err in c.execute(
                "SELECT connection_id,desired_enabled,effective_enabled,updated_at,last_error FROM apex_trade_controls"):
            switches[cid] = {"desired": desired, "effective": eff, "updated_at": iso(upd), "last_error": err}
        c.close()
    except sqlite3.Error:
        pass

    accounts, qual_ids, sent_total = [], set(), 0
    for label, broker, env, last4, sdir, timer in RUNNERS:
        active, result = unit(timer)
        st = jload(sdir + "/status.json") or {}
        st_ts = parse(st.get("checked_utc"))
        dec = scan_decisions(sdir + "/decisions.jsonl", cache)
        qual_ids.update(dec.get("qualified_ids") or [])
        sent_total += dec.get("sent_24h") or 0
        t = th.get(last4, {})
        sw = switches.get(t.get("cid"), {})
        ps = st.get("portal_switch") or {}
        runner_open = st.get("open_positions")
        if runner_open is None:
            runner_open = st.get("copier_positions")
        other_open = st.get("other_strategy_positions")
        cdet = jload(sdir + "/confirm-detail.json") or {}
        note_txt = note_text(sw.get("last_error"), cdet) if sw.get("last_error") else None
        broker_open = t.get("positions")
        th_age = age(parse(t.get("synced_at")))
        reasons, state = [], "OK"
        if active != "active":
            state, reasons = "DOWN", ["runner timer " + active]
        elif st_ts is None or age(st_ts) > 600:
            state, reasons = "DOWN", ["runner status not updated for %s s" % (age(st_ts) if st_ts else "?")]
        else:
            if st.get("status") == "REFUSED":
                reasons.append("runner refused: " + str(st.get("reason") or "unknown"))
            if sw.get("desired") == 1 and sw.get("effective") != 1:
                reasons.append("portal switch ON but not confirmed: " + (note_txt or "pending"))
            if sw.get("desired") == 0:
                reasons.append("portal switch OFF")
            if th_age is None or th_age > 300:
                reasons.append("broker positions not synced recently")
            if reasons:
                state = "WARNING"
        accounts.append({
            "label": label, "broker": broker, "environment": env, "account": "••••" + last4,
            "state": state, "reasons": reasons,
            "timer": active, "last_result": result,
            "last_eval_at": iso(st_ts), "last_eval_age_s": age(st_ts),
            "last_decision_at": dec.get("last_decision_at"),
            "orders_sent_24h": dec.get("sent_24h"),
            "switch_desired": sw.get("desired"), "switch_effective": sw.get("effective"),
            "switch_note": sw.get("last_error"), "switch_updated_at": sw.get("updated_at"),
            "guard": st.get("guard"), "mode": st.get("mode"),
            "broker_open_positions": broker_open, "runner_open_positions": runner_open,
            "other_strategy_open_positions": other_open, "switch_note_text": note_txt,
            "equity": t.get("equity"), "currency": t.get("currency"),
            "broker_sync_age_s": th_age, "broker_connection": t.get("connection_status"),
        })

    # Research OS
    ros = jload(ROS_JSON) or {}
    ros_ts = parse(ros.get("generated_at"))
    ros_active, ros_result = unit("abutron-research-os.timer")
    ic = next((b for b in ros.get("brokers") or [] if b.get("broker") == "ic_markets"), {})
    now_qual = [s.get("symbol") for s in ic.get("symbols") or []
                if (s.get("plan") or {}).get("status") not in ("NO_TRADE", "STALE", None)
                and ((s.get("plan") or {}).get("confidence") or 0) >= 0.85]
    sig_reasons, sig_state = [], "OK"
    if ros_active != "active":
        sig_state, sig_reasons = "DOWN", ["Research OS timer " + ros_active]
    elif ros_ts is None or age(ros_ts) > 1800:
        sig_state, sig_reasons = "DOWN", ["no Research OS scan for %s min" % (age(ros_ts) // 60 if ros_ts else "?")]
    elif ic.get("status") not in ("OK",):
        sig_state = "WARNING" if not market_closed() else "OK"
        sig_reasons = ["feed %s (%s of %s symbols fresh)%s" % (ic.get("status"), ic.get("fresh_quotes"), ic.get("symbol_count"),
                       " · market closed" if market_closed() else "")]
    signals = {"state": sig_state, "reasons": sig_reasons, "last_scan_at": iso(ros_ts), "last_scan_age_s": age(ros_ts),
               "timer": ros_active, "last_result": ros_result, "feed_status": ic.get("status"),
               "fresh_symbols": ic.get("fresh_quotes"), "symbols": ic.get("symbol_count"),
               "qualified_now": now_qual, "qualified_plans_24h": len(qual_ids), "min_confidence": 0.85,
               "runner_orders_sent_24h": sent_total, "market_closed": market_closed()}

    # Risk & reconciliation
    risk_reasons = []
    for a in accounts:
        b, r = a["broker_open_positions"], a["runner_open_positions"]
        o = a.get("other_strategy_open_positions")
        if a["switch_note"] and "RISK" in str(a["switch_note"]):
            risk_reasons.append("%s: %s" % (a["label"], a.get("switch_note_text") or a["switch_note"]))
        if isinstance(b, int) and isinstance(r, int) and isinstance(o, int):
            if r + o != b:
                risk_reasons.append("%s: runner %d + copier/other %d open but broker shows %d" % (a["label"], r, o, b))
        elif isinstance(b, int) and isinstance(r, int) and r > b:
            risk_reasons.append("%s: runner tracks %d open but broker shows %d" % (a["label"], r, b))
        if a["broker_sync_age_s"] is None or a["broker_sync_age_s"] > 300:
            risk_reasons.append("%s: broker positions stale" % a["label"])
    risk = {"state": "WARNING" if risk_reasons else "OK", "reasons": risk_reasons,
            "broker_open_total": sum(a["broker_open_positions"] or 0 for a in accounts),
            "per_account": [{"label": a["label"], "broker_open": a["broker_open_positions"],
                             "runner_open": a["runner_open_positions"], "other_open": a.get("other_strategy_open_positions"),
                             "sync_age_s": a["broker_sync_age_s"]} for a in accounts]}

    out = {"schema": "abutron.apex.runtime_health.readonly.v1", "checked_at_utc": iso(NOW),
           "environment": "DEMO+LIVE", "execution_authority": False, "portfolio_ceiling_pct": 20,
           "deriv": {}, "fpmarkets": {},
           "icmarkets": {"status": "SEE_V2"},
           "v2": {"source": "abutron-admin-health-publish", "market_closed": market_closed(),
                  "accounts": accounts, "signals": signals, "risk": risk}}
    data = json.dumps(out, separators=(",", ":"))
    if len(data) > 31000:
        for a in out["v2"]["accounts"]:
            a["reasons"] = a["reasons"][:2]
        data = json.dumps(out, separators=(",", ":"))[:31000]
    fd, tmp = tempfile.mkstemp(dir=str(OUT.parent), prefix=".ui-health.")
    with os.fdopen(fd, "w") as f:
        f.write(data)
    os.chmod(tmp, 0o644)
    os.replace(tmp, OUT)
    CACHE.parent.mkdir(mode=0o755, exist_ok=True)
    CACHE.write_text(json.dumps(cache))


if __name__ == "__main__":
    main()
