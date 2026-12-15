#!/usr/bin/env python3
"""Research OS operator feed: read-only summary of Research OS decisions/orders per demo account
and graded plan outcomes, for the operator-only /apex/ page.
Reads runner decision logs and Research OS outcomes (read only). Writes ONE file:
/var/lib/apex/operator-live/ros-activity.json (root:apexagent 0640). No broker access, no orders, no secrets."""
import json, os, sys, tempfile, time, collections, datetime as dt

OUT = "/var/lib/apex/operator-live/ros-activity.json"
OUTCOMES = "/var/lib/abutron-research-os/outcomes.jsonl"
ACCOUNTS = [
    ("FP0512", "fp_markets", "/var/lib/abutron-v9-production-fp-0512/research-os-decisions.jsonl"),
    ("FP1622", "fp_markets", "/var/lib/abutron-v9-production-fp-1622/research-os-decisions.jsonl"),
    ("FP1636", "fp_markets", "/var/lib/abutron-v9-production-fp-1636/research-os-decisions.jsonl"),
    ("FP2582", "fp_markets", "/var/lib/abutron-v9-production-fp-2582/research-os-decisions.jsonl"),
    ("IC9310", "ic_markets", "/var/lib/abutron-ic-demo-9310/decisions.jsonl"),
    ("IC9839", "ic_markets", "/var/lib/abutron-ic-demo-9839/decisions.jsonl"),
]
TAIL_BYTES = 3_000_000


def tail_rows(path, nbytes=TAIL_BYTES):
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            if size > nbytes:
                f.seek(size - nbytes)
                f.readline()
            data = f.read().decode("utf-8", "replace")
    except OSError:
        return None
    rows = []
    for line in data.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            pass
    return rows


def parse_ts(s):
    try:
        return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None


def is_ros(r):
    return r.get("source") == "research_os" or r.get("trigger") == "RESEARCH_OS"


def slim(r):
    ros = r.get("research_os") or {}
    return {
        "ts": r.get("ts_utc"),
        "symbol": r.get("symbol"),
        "side": r.get("side"),
        "decision": r.get("decision"),
        "reason": r.get("reason"),
        "price": r.get("price"),
        "stop": r.get("stop_loss"),
        "target": r.get("take_profit"),
        "confidence": r.get("ros_confidence", ros.get("ros_confidence")),
        "plan_id": r.get("ros_plan_id", ros.get("ros_plan_id")),
        "lots": r.get("lots") or r.get("volume"),
    }


def build():
    now = dt.datetime.now(dt.timezone.utc)
    cutoff = now - dt.timedelta(hours=24)
    accts = []
    for label, broker, path in ACCOUNTS:
        rows = tail_rows(path)
        if rows is None:
            accts.append({"label": label, "broker": broker, "status": "NO_LOG"})
            continue
        ros = []
        old_paused = 0
        for r in rows:
            t = parse_ts(r.get("ts_utc"))
            if t is None or t < cutoff:
                continue
            if is_ros(r):
                ros.append(r)
            elif r.get("source") == "old_engine":
                old_paused += 1
        dec = collections.Counter(r.get("decision") for r in ros)
        reasons = collections.Counter((r.get("reason") or "-") for r in ros if r.get("decision") == "HOLD")
        sent = [slim(r) for r in ros if r.get("decision") in ("SENT", "WOULD_SEND")]
        # collapse repeated identical rows (same plan/symbol/side/decision)
        seen, uniq = set(), []
        for s in reversed(sent):
            k = (s["plan_id"], s["symbol"], s["side"], s["decision"], s["ts"][:16] if s["ts"] else None)
            if k in seen:
                continue
            seen.add(k)
            uniq.append(s)
        uniq.reverse()
        last_ts = max((r.get("ts_utc") for r in ros if r.get("ts_utc")), default=None)
        holds = [slim(r) for r in ros if r.get("decision") == "HOLD" and r.get("reason") != "ROS_ALREADY_ACTED"]
        accts.append({
            "label": label, "broker": broker, "status": "OK",
            "last_ros_decision_at": last_ts,
            "counts_24h": dict(dec),
            "hold_reasons_24h": [{"reason": k, "n": v} for k, v in reasons.most_common(8)],
            "old_engine_entries_paused_24h": old_paused,
            "orders_24h": uniq[-25:],
            "recent_holds": holds[-12:],
        })
    outcomes = tail_rows(OUTCOMES, 1_500_000) or []
    graded = []
    for o in outcomes:
        if o.get("result") in ("TP", "SL", "EXPIRED"):
            graded.append({k: o.get(k) for k in ("broker", "symbol", "direction", "result", "r", "confidence",
                                                 "entry", "stop", "target", "scan_at", "resolved_at", "mfe_r", "mae_r")})
    graded.sort(key=lambda x: x.get("resolved_at") or "")
    return {
        "schema": "abutron.ros_operator_activity.v1",
        "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "note": "Read-only summary of Research OS decisions per demo account and graded plan results. No orders are placed from this page.",
        "accounts": accts,
        "graded_recent": graded[-60:][::-1],
        "graded_total": len(graded),
    }



# ---------------- v2 additions (read-only) ----------------
import re, subprocess
SAST = dt.timezone(dt.timedelta(hours=2))
LEDGER_DIR = "/var/lib/abutron-research-os/ledger"
FP_OPS = "/var/lib/apex/operator-live/fp-v9-ops-snapshot.json"
ACKS = {"FP0512": "/var/lib/abutron-fp-execution/activation/latest.json",
        "FP1622": "/var/lib/abutron-fp-execution/1622/activation/latest.json",
        "FP1636": "/var/lib/abutron-fp-execution/1636/activation/latest.json",
        "FP2582": "/var/lib/abutron-fp-execution/2582/activation/latest.json"}
RUNNERS = {"FP0512": "abutron-v9-production-fp-0512.service", "FP1622": "abutron-v9-production-fp-1622.service",
           "FP1636": "abutron-v9-production-fp-1636.service", "FP2582": "abutron-v9-production-fp-2582.service",
           "IC9310": "abutron-ic-demo-9310.service", "IC9839": "abutron-ic-demo-9839.service"}
RULE_KEY = re.compile(r"^ABUTRON_(ROS_[A-Z_]+|FP_ENTRY_SOURCE|IC_ENTRY_SOURCE|ENTRY_SOURCE|NEWS_FILTER|MACROSS_RISK_PCT|"
                      r"MACROSS_EA_CAP_PCT|EQ_DAILY_LOSS_CAP_PCT|EQ_MAX_CONCURRENT|ENTRY_PAUSE_SAST|"
                      r"IC_GOLD_MAX_RISK_PCT|IC_MAX_OPEN|IC_OWNER_RISK_MAX_PCT|FP_PER_TRADE_PCT|NO_OWNER_AGG_CAP)$")
RULE_VAL = re.compile(r"^[A-Za-z0-9_.,:+\-]{0,120}$")
# Code the feed reads so Risk-guard values cannot drift from what the runners actually use.
FP_ROS_ENTRY_GLOB = "/opt/abutron-learner-hook-*/fp0512/src/abutron/agent/research_os_entry.py"
IC_RUNNER = "/opt/abutron-ic-demo-trading/ic_demo_runner.py"
IC_EA = "/opt/abutron-ic-demo-trading/mql5/AbutronICDemoTraderV1.mq5"
ROS_SCANNER = "/opt/abutron-research-os/src/app/research_os/scanner.py"
ROS_JSON = "/var/lib/abutron-research-os/research-os.json"
CYCLE_JSON = "/var/lib/abutron-research-cycle/latest.json"
REMOVED_NOFILTERS = "removed (Research OS no-filters)"


def read_json(p):
    try:
        with open(p) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def sysctl(args):
    try:
        return subprocess.run(["systemctl"] + args, capture_output=True, text=True, timeout=8).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def runner_rules(unit):
    rules = {}
    env = sysctl(["show", unit, "-p", "Environment", "--value"])
    files = sysctl(["show", unit, "-p", "EnvironmentFiles", "--value"])
    pairs = []
    for tok in env.split():
        if "=" in tok:
            pairs.append(tok.split("=", 1))
    for line in files.splitlines():
        path = line.split(" (")[0].strip()
        if not path:
            continue
        try:
            for l in open(path):
                l = l.strip()
                if l and not l.startswith("#") and "=" in l:
                    k, v = l.split("=", 1)
                    pairs.append([k.strip(), v.strip().strip('"')])
        except OSError:
            pass
    for k, v in pairs:
        if RULE_KEY.match(k) and RULE_VAL.match(v):
            rules[k] = v
    return rules


def today_ledger():
    today = dt.datetime.now(SAST).date()
    scans, actionable, plans_now = {}, {}, {}
    try:
        files = sorted(f for f in os.listdir(LEDGER_DIR) if f.startswith("plans-"))[-2:]
    except OSError:
        files = []
    for fn in files:
        for r in tail_rows(os.path.join(LEDGER_DIR, fn), 20_000_000) or []:
            t = parse_ts(r.get("scan_at"))
            if not t or t.astimezone(SAST).date() != today:
                continue
            b = r.get("broker") or "?"
            scans.setdefault(b, set()).add(r.get("scan_ts"))
            if r.get("status") == "PLAN" and r.get("episode_new"):
                actionable[b] = actionable.get(b, 0) + 1
    return {"date_sast": today.isoformat(), "scans": {b: len(v) for b, v in scans.items()},
            "scans_total": len(set().union(*scans.values())) if scans else 0, "new_actionable_plans": actionable}


def curve():
    rows = []
    for o in tail_rows(OUTCOMES, 20_000_000) or []:
        if o.get("result") in ("TP", "SL", "EXPIRED") and o.get("resolved_at"):
            rows.append((o["resolved_at"], o.get("broker"), float(o.get("r") or 0)))
    rows.sort()
    cum = {"fp_markets": 0.0, "ic_markets": 0.0}
    pts = []
    for ts, b, r in rows:
        if b in cum:
            cum[b] += r
        pts.append({"t": ts, "fp": round(cum["fp_markets"], 2), "ic": round(cum["ic_markets"], 2)})
    return pts


# 12 Dec 2026 (display only): the IC runner status counts only its own positions (it drops
# ABUTRON_IC_IGNORE_MAGICS), so the Portfolio page showed OPEN 0 while gold trades were open.
# Read the account's real open positions from the client trade-history export (written every 60 s
# from the IC EA account export). Falls back to the runner status if that export is unusable.
IC_TRADE_HISTORY_DIR = "/var/lib/apex-signup/client-trade-history"


def ic_account_positions(suffix):
    if not suffix or not isinstance(suffix, str) or not suffix.isalnum():
        return None
    try:
        names = [n for n in os.listdir(IC_TRADE_HISTORY_DIR) if n.endswith(suffix + ".json")]
    except OSError:
        return None
    if len(names) != 1:
        return None
    d = read_json(os.path.join(IC_TRADE_HISTORY_DIR, names[0]))
    if not isinstance(d, dict) or d.get("available") is False or d.get("stale") is True:
        return None
    synced = d.get("source_synced_at_utc") or d.get("generated_at_utc")
    try:
        import datetime as _dt
        age = _dt.datetime.now(_dt.timezone.utc).timestamp() - _dt.datetime.fromisoformat(str(synced).replace("Z", "+00:00")).timestamp()
        if age > 600:
            return None
    except Exception:
        return None
    pos = d.get("positions")
    if not isinstance(pos, list):
        return None
    return [{"symbol": t.get("symbol"), "side": t.get("side"), "volume": t.get("volume"),
             "entry": t.get("open_price"), "sl": t.get("stop_loss"), "tp": t.get("take_profit"),
             "floating_pnl_usd": t.get("floating_pnl")} for t in pos[:20] if isinstance(t, dict)]



def accounts_state():
    out = {}
    ops = read_json(FP_OPS) or {}
    for k, a in (ops.get("accounts") or {}).items():
        lab = "FP" + k
        ack = read_json(ACKS.get(lab, "")) or {}
        out[lab] = {"broker": "fp_markets", "source": "fp-v9-ops snapshot", "checked_at": ops.get("checked_at_utc"),
                    "connected": a.get("connected"), "open_count": a.get("open_count"),
                    "floating_pnl_usd": a.get("floating_pnl_usd"), "today_realized_pnl_usd": a.get("today_realized_pnl_usd"),
                    "today_closed_trades": a.get("today_closed_trades"),
                    "broker_approval": ack.get("status"), "broker_approval_at": ack.get("checked_at_utc"),
                    "open_trades": [{x: t.get(x) for x in ("symbol", "side", "volume", "entry", "sl", "tp", "floating_pnl_usd")}
                                    for t in (a.get("open_trades") or [])][:20]}
    for acct in ("9310", "9839"):
        st = read_json("/var/lib/abutron-ic-demo-%s/status.json" % acct) or {}
        sw = st.get("portal_switch") or {}
        _icp = ic_account_positions(st.get("connection_id_suffix"))
        out["IC" + acct] = {"broker": "ic_markets", "source": "IC runner status", "checked_at": st.get("checked_utc"),
                            "connected": st.get("status") == "OK", "open_count": len(_icp) if _icp is not None else st.get("open_positions"),
                            "balance": st.get("balance"), "equity": st.get("equity"),
                            "floating_pnl_usd": round(st["equity"] - st["balance"], 2) if isinstance(st.get("equity"), (int, float)) and isinstance(st.get("balance"), (int, float)) else None,
                            "broker_approval": "ON" if sw.get("effective_enabled") == 1 else ("OFF" if sw else None),
                            "entry_source": st.get("entry_source"), "mode": st.get("mode"), "open_trades": _icp if _icp is not None else []}
    return out


def live_lock():
    t = "abutron-v9-live-fp-5274.timer"
    en, ac = sysctl(["is-enabled", t]), sysctl(["is-active", t])
    ros = read_json("/var/lib/abutron-research-os/research-os.json") or {}
    locked = en in ("disabled", "masked") and ac != "active" and ros.get("execution_enabled") is False
    return {"locked": locked, "live_5274_timer_enabled": en, "live_5274_timer_active": ac,
            "research_os_execution_enabled": ros.get("execution_enabled")}


_build_v1 = build


def build():
    doc = _build_v1()
    doc["schema"] = "abutron.ros_operator_activity.v2"
    doc["today"] = today_ledger()
    doc["curve"] = curve()
    doc["account_state"] = accounts_state()
    doc["rules"] = {lab: runner_rules(u) for lab, u in RUNNERS.items()}
    doc["live_lock"] = live_lock()
    doc["research_os_timer"] = {"active": sysctl(["is-active", "abutron-research-os.timer"]),
                                "last_result": sysctl(["show", "-p", "Result", "--value", "abutron-research-os.service"])}
    doc["schema"] = "abutron.ros_operator_activity.v3"
    doc["rules_in_force"] = rules_in_force(doc["rules"], doc["live_lock"])
    doc["cycle"] = cycle_snapshot()
    return doc



def _read_text(path):
    try:
        return open(path, encoding="utf-8", errors="replace").read()
    except OSError:
        return ""


def _first_glob(pattern):
    import glob
    hits = sorted(glob.glob(pattern))
    return hits[-1] if hits else ""


def _re_search(pattern, text, group=1, flags=0):
    m = re.search(pattern, text, flags)
    return m.group(group) if m else None


def code_defaults():
    """Parse the live runner and Research OS sources. Missing files -> omitted keys, never invented."""
    out = {}
    fp = _read_text(_first_glob(FP_ROS_ENTRY_GLOB))
    ic = _read_text(IC_RUNNER)
    ea = _read_text(IC_EA)
    sc = _read_text(ROS_SCANNER)
    if fp:
        def _f(key, pat):
            v = _re_search(pat, fp)
            if v is not None:
                out[key] = v
        _f("fp_zone_tol_r", r'_f\(\s*"ABUTRON_ROS_ZONE_TOL_R"\s*,\s*([0-9.]+)\s*\)')
        _f("fp_rr", r'_f\(\s*"ABUTRON_ROS_RR"\s*,\s*([0-9.]+)\s*\)')
        _f("fp_max_age_s", r'_f\(\s*"ABUTRON_ROS_MAX_AGE_S"\s*,\s*([0-9.]+)\s*\)')
        _f("fp_risk_pct", r'_f\(\s*"ABUTRON_ROS_RISK_PCT"\s*,\s*([0-9.]+)\s*\)')
        _f("fp_ea_cap_pct", r'_f\(\s*"ABUTRON_MACROSS_EA_CAP_PCT"\s*,\s*([0-9.]+)\s*\)')
        _f("fp_headroom", r'_f\(\s*"ABUTRON_ROS_CAP_HEADROOM"\s*,\s*([0-9.]+)\s*\)')
        _f("fp_exclude_default", r'ABUTRON_ROS_EXCLUDE_SYMBOLS"\s*,\s*"([^"]+)"')
        out["fp_already_acted"] = "ROS_ALREADY_ACTED" in fp
        acc = _re_search(r'b\.get\("status"\)\s+not in\s+\(([^)]+)\)', fp)
        if acc:
            out["fp_accept_statuses"] = [x.strip().strip("\"'") for x in acc.split(",") if x.strip().strip("\"'")]
    if ic:
        out["ic_owner_default_pct"] = _re_search(r'ABUTRON_IC_OWNER_RISK_MAX_PCT"\s*,\s*"([0-9.]+)"', ic)
        out["ic_owner_headroom"] = _re_search(r'_omax\s*\*\s*([0-9.]+)\s*-\s*_open', ic)
        out["ic_already_acted"] = "ROS_ALREADY_ACTED" in ic
        out["ic_zone_tol_r"] = _re_search(r'ABUTRON_ROS_ZONE_TOL_R"\s*,\s*"([0-9.]+)"', ic)
        out["ic_max_age_s"] = _re_search(r'ABUTRON_ROS_MAX_AGE_S"\s*,\s*"([0-9.]+)"', ic)
        acc = _re_search(r'b\.get\("status"\)\s+not in\s+\(([^)]+)\)', ic)
        if acc:
            out["ic_accept_statuses"] = [x.strip().strip("\"'") for x in acc.split(",") if x.strip().strip("\"'")]
        block = _re_search(r"ROS_MAP\s*=\s*(\{[^}]+\})", ic)
        if block:
            try:
                out["ic_ros_map"] = ast_dict(block)
            except Exception:
                pass
    if ea:
        out["ic_ea_version"] = _re_search(r'#property\s+version\s+"([^"]+)"', ea)
        out["ic_ea_max_open"] = _re_search(r'const\s+int\s+MAX_OPEN\s*=\s*([0-9]+)\s*;', ea)
    if sc:
        out["scanner_partial"] = '"PARTIAL"' in sc and "fresh_quotes" in sc
        acc = _re_search(r'Runners accept ([^\n]+)', sc)
        if acc:
            out["scanner_accepts"] = acc.strip().rstrip(".")
    return out


def ast_dict(src):
    import ast
    return ast.literal_eval(src)


def _pct_num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _fmt_pct(v, digits=2):
    if v is None or not isinstance(v, (int, float)):
        return None
    t = ("%." + str(digits) + "f") % v
    if "." in t:
        t = t.rstrip("0").rstrip(".")
    return t + "%"


def ic_excluded(rules, defaults):
    enabled = [x.strip() for x in (rules.get("ABUTRON_ROS_SYMBOLS") or "").split(",") if x.strip()]
    mp = defaults.get("ic_ros_map") or {}
    if not enabled or not mp:
        return None
    enabled_u = {x.upper() for x in enabled}
    out = []
    for canon, runner in mp.items():
        if str(runner).upper() not in enabled_u and str(canon).upper() not in enabled_u:
            out.append(str(canon))
    pref = ["USDJPY", "USDCHF"]
    out = sorted(out, key=lambda x: (pref.index(x) if x in pref else 99, x))
    return ",".join(out) if out else "none"


def staleness_value():
    ros = read_json(ROS_JSON) or {}
    parts = []
    for b in ros.get("brokers") or []:
        name = {"fp_markets": "FP", "ic_markets": "IC"}.get(b.get("broker"), b.get("broker"))
        st = b.get("status") or "–"
        stale = [s.get("symbol") for s in (b.get("health") or {}).get("symbols") or [] if s.get("status") == "STALE"]
        bit = "%s %s" % (name, st)
        if stale:
            bit += " (" + ", ".join(stale) + " stale)"
        parts.append(bit)
    if not parts:
        return None
    return " · ".join(parts)


def row(rid, label, state, value, source=""):
    d = {"id": rid, "label": label, "state": state, "value": value}
    if source:
        d["source"] = source
    return d


def rules_in_force(raw, lock):
    """Per-account rules actually applied to Research OS entries (env + the live runner/EA/scanner code)."""
    defaults = code_defaults()
    stale = staleness_value()
    accounts = {}
    for lab, rules in (raw or {}).items():
        fp = lab.startswith("FP")
        ic = lab.startswith("IC")
        nf = rules.get("ABUTRON_ROS_NO_FILTERS") == "1"
        rows = []

        conf = _pct_num(rules.get("ABUTRON_ROS_MIN_CONF"))
        if conf is not None:
            rows.append(row("min_conf", "Confidence floor", "active",
                            _fmt_pct(conf * 100 if conf <= 1 else conf, 0), "ABUTRON_ROS_MIN_CONF"))
        else:
            rows.append(row("min_conf", "Confidence floor", "unknown", "–"))

        want = _pct_num(rules.get("ABUTRON_ROS_RISK_PCT"))
        if want is None and not fp:
            want = _pct_num(rules.get("ABUTRON_FP_PER_TRADE_PCT") or rules.get("ABUTRON_MACROSS_RISK_PCT"))
        head = _pct_num(rules.get("ABUTRON_ROS_CAP_HEADROOM"))
        if head is None and fp:
            head = _pct_num(defaults.get("fp_headroom"))
        ea = _pct_num(rules.get("ABUTRON_MACROSS_EA_CAP_PCT"))
        if want is not None and fp and head is not None:
            cap_src = ea if ea is not None else want
            used = min(want, cap_src) * head
            note = "%s × %s" % (_fmt_pct(want), head)
            if ea is not None:
                note += ", capped by the EA %s" % _fmt_pct(ea)
            rows.append(row("risk", "Risk per trade (ROS)", "active",
                            "%s (%s)" % (_fmt_pct(used, 2), note),
                            "ABUTRON_ROS_RISK_PCT,ABUTRON_ROS_CAP_HEADROOM,ABUTRON_MACROSS_EA_CAP_PCT"))
        elif want is not None:
            rows.append(row("risk", "Risk per trade (ROS)", "active", _fmt_pct(want),
                            "ABUTRON_FP_PER_TRADE_PCT" if "ABUTRON_ROS_RISK_PCT" not in rules else "ABUTRON_ROS_RISK_PCT"))
        else:
            rows.append(row("risk", "Risk per trade (ROS)", "unknown", "–"))

        if fp and ea is not None:
            note = _fmt_pct(ea, 2)
            if lab != "FP0512":
                note += " until the routine raises it"
            rows.append(row("ea_cap", "EA risk cap", "active", note, "ABUTRON_MACROSS_EA_CAP_PCT"))
        else:
            rows.append(row("ea_cap", "EA risk cap", "n/a" if ic else "unknown", "–"))

        rr = rules.get("ABUTRON_ROS_RR") or (defaults.get("fp_rr") if fp else None)
        if rr:
            rows.append(row("rr", "Reward : risk", "active", "%s : 1" % rr, "ABUTRON_ROS_RR" if rules.get("ABUTRON_ROS_RR") else "plan target / code default"))
        elif ic:
            rows.append(row("rr", "Reward : risk", "active", "from the Research OS plan", "plan target"))
        else:
            rows.append(row("rr", "Reward : risk", "unknown", "–"))

        age = _pct_num(rules.get("ABUTRON_ROS_MAX_AGE_S") or (defaults.get("fp_max_age_s") if fp else defaults.get("ic_max_age_s")))
        if age is not None:
            rows.append(row("max_age", "Max plan age", "active", "%s min" % int(round(age / 60)), "ABUTRON_ROS_MAX_AGE_S"))
        else:
            rows.append(row("max_age", "Max plan age", "unknown", "–"))

        acted = (fp and defaults.get("fp_already_acted")) or (ic and defaults.get("ic_already_acted"))
        rows.append(row("once", "Each plan once per account", "active" if acted else "unknown",
                        "yes (episode + side)" if acted else "–", "ROS_ALREADY_ACTED"))

        tol = rules.get("ABUTRON_ROS_ZONE_TOL_R") or (defaults.get("fp_zone_tol_r") if fp else defaults.get("ic_zone_tol_r"))
        if tol:
            rows.append(row("zone", "Entry zone", "active", "price inside plan zone ± %sR" % tol, "ABUTRON_ROS_ZONE_TOL_R"))
        else:
            rows.append(row("zone", "Entry zone", "unknown", "–"))

        if ic:
            omax = _pct_num(rules.get("ABUTRON_IC_OWNER_RISK_MAX_PCT") or defaults.get("ic_owner_default_pct"))
            oh = _pct_num(defaults.get("ic_owner_headroom")) or 0.95
            if omax is not None and omax > 0:
                rows.append(row("ic_owner", "IC open-risk guard", "active",
                                "%s (%s × %s)" % (_fmt_pct(omax * oh, 2), _fmt_pct(omax, 0), oh),
                                "ABUTRON_IC_OWNER_RISK_MAX_PCT"))
            else:
                rows.append(row("ic_owner", "IC open-risk guard", "unknown", "–"))
            mx = defaults.get("ic_ea_max_open")
            ver = defaults.get("ic_ea_version")
            if mx:
                rows.append(row("ic_max_open", "IC EA max open positions", "active",
                                "%s (hard-coded in EA v%s)" % (mx, ver or "?"),
                                "AbutronICDemoTraderV1.mq5 MAX_OPEN"))
            else:
                rows.append(row("ic_max_open", "IC EA max open positions", "unknown", "–"))
        else:
            rows.append(row("ic_owner", "IC open-risk guard", "n/a", "–"))
            rows.append(row("ic_max_open", "IC EA max open positions", "n/a", "–"))

        if fp:
            if rules.get("ABUTRON_NO_OWNER_AGG_CAP") == "1":
                rows.append(row("fp_agg", "FP owner aggregate cap", "removed",
                                "removed (ABUTRON_NO_OWNER_AGG_CAP=1)", "ABUTRON_NO_OWNER_AGG_CAP"))
            elif rules.get("ABUTRON_NO_OWNER_AGG_CAP") == "0":
                rows.append(row("fp_agg", "FP owner aggregate cap", "active", "on", "ABUTRON_NO_OWNER_AGG_CAP"))
            else:
                rows.append(row("fp_agg", "FP owner aggregate cap", "unknown", "–"))
        else:
            rows.append(row("fp_agg", "FP owner aggregate cap", "n/a", "–"))

        if stale:
            acc = " / ".join(defaults.get("fp_accept_statuses") or defaults.get("ic_accept_statuses") or ["OK", "PARTIAL"])
            rows.append(row("staleness", "Per-symbol staleness", "active",
                            "%s · runners accept %s" % (stale, acc), "research-os.json + scanner.py"))
        else:
            rows.append(row("staleness", "Per-symbol staleness", "unknown", "–"))

        locked = (lock or {}).get("locked")
        rows.append(row("live_lock", "Live trading", "active" if locked else "warn",
                        "locked" if locked else "lock not verified", "live_lock()"))

        # Filters the no-filters path ignores for Research OS entries (even if the env still has a value).
        def removed_or(raw_id, label, env_key, fmt=lambda v: v or "–"):
            rawv = rules.get(env_key)
            if nf:
                rows.append(row(raw_id, label, "removed", REMOVED_NOFILTERS,
                                "ABUTRON_ROS_NO_FILTERS=1 (raw %s=%s)" % (env_key, rawv or "unset")))
            else:
                rows.append(row(raw_id, label, "active", fmt(rawv), env_key))
        removed_or("max_concurrent", "Max concurrent", "ABUTRON_EQ_MAX_CONCURRENT")
        removed_or("daily_loss", "Daily loss cap", "ABUTRON_EQ_DAILY_LOSS_CAP_PCT",
                   lambda v: ("%s%%" % v) if v else "–")
        removed_or("entry_pause", "Entry pause (SAST)", "ABUTRON_ENTRY_PAUSE_SAST")
        removed_or("news", "News filter", "ABUTRON_NEWS_FILTER",
                   lambda v: "off" if v == "0" else ("on" if v else "–"))

        if nf:
            rows.append(row("legacy", "Legacy filters", "removed", REMOVED_NOFILTERS, "ABUTRON_ROS_NO_FILTERS"))
        else:
            rows.append(row("legacy", "Legacy filters", "active", "see entry-quality gate", ""))

        if fp:
            excl = rules.get("ABUTRON_ROS_EXCLUDE_SYMBOLS") or defaults.get("fp_exclude_default") or ""
            rows.append(row("exclude", "Excluded symbols", "active", excl or "none", "ABUTRON_ROS_EXCLUDE_SYMBOLS"))
        else:
            excl = ic_excluded(rules, defaults)
            rows.append(row("exclude", "Excluded symbols", "active",
                            excl if excl is not None else "–", "ABUTRON_ROS_SYMBOLS"))

        accounts[lab] = {"no_filters": nf, "rows": rows}
    return {"schema": "abutron.ros_rules_in_force.v1", "defaults_found": {k: defaults[k] for k in defaults if k != "ic_ros_map"},
            "accounts": accounts}


def cycle_snapshot():
    """Optional hook for the nightly research cycle. The cycle itself is built by a separate worker.
    Expected file: /var/lib/abutron-research-cycle/latest.json
    {
      "schema": "abutron.research_cycle.v1",
      "generated_at": "<ISO-8601 Z>",
      "cycle_id": "<string>",
      "status": "complete|running|failed",
      "experiments": [{"id","name","status","hypothesis","result","started_at","finished_at"}],
      "backtests": [{"id","name","symbol","period","metrics": {"sharpe","sum_r","win_rate","max_dd","n"}}],
      "strategies": [{"id","name","broker","status","metrics": {"episodes","resolved","win_rate","avg_r","sum_r","profit_factor"}}]
    }
    Until that file exists with this schema, activity.cycle is null and those panels stay on 'No data yet'.
    """
    d = read_json(CYCLE_JSON)
    if not isinstance(d, dict) or d.get("schema") != "abutron.research_cycle.v1":
        return None
    keep = ("schema", "generated_at", "cycle_id", "status", "experiments", "backtests", "strategies",
            "cycle", "started_at", "finished_at", "runtime_s", "holdout_start", "gate", "summary", "data", "baseline_verification", "method")
    out = {k: d.get(k) for k in keep}
    out["schedule"] = cycle_schedule()
    return out


def cycle_schedule():
    """last/next run of abutron-research-cycle.timer (3x/day before Asia, London, New York)."""
    import datetime as _dt
    res = {"times_sast": ["01:10", "08:40", "15:35"], "last_run": None, "next_run": None}
    for key, prop in (("last_run", "LastTriggerUSec"), ("next_run", "NextElapseUSecRealtime")):
        v = sysctl(["show", "abutron-research-cycle.timer", "-p", prop, "--value", "--timestamp=utc"])
        try:
            res[key] = _dt.datetime.strptime(v.split(" ", 1)[1], "%Y-%m-%d %H:%M:%S UTC").strftime("%Y-%m-%dT%H:%M:%SZ")
        except (IndexError, ValueError):
            pass
    return res


def main():
    doc = build()
    d = os.path.dirname(OUT)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".ros-activity.")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(doc, f, separators=(",", ":"))
        os.chmod(tmp, 0o640)
        try:
            import grp
            os.chown(tmp, 0, grp.getgrnam("apexagent").gr_gid)
        except (KeyError, OSError):
            pass
        os.replace(tmp, OUT)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
