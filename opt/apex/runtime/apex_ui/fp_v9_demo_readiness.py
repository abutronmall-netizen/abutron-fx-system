"""Read-only, sanitized FP Markets DEMO V9 dashboard status.

The web process never reads private broker/brain files and has no trade authority.
"""
from __future__ import annotations
import json
import os
import stat
from datetime import datetime, timezone
from pathlib import Path

SOURCE = Path("/var/lib/apex/operator-live/fp-v9-demo-readiness.json")
SCHEMA = "abutron.apex.operator.fp_v9_demo_readiness.v1"
EXPECTED = {"0512", "1622", "1636", "2582"}
ALLOWED_STATUS = {"COMPLETE_13_OF_13", "PARTIAL_INFERENCE", "UNVERIFIED"}

def unavailable(code: str):
    return {
        "available": False,
        "status": "UNVERIFIED",
        "reason_code": code,
        "broker": "FP Markets",
        "environment": "DEMO",
        "accounts": {},
        "ready_for_order_execution": False,
    }

def safe_alerts(data):
    raw = data.get("coverage_alerts", {})
    if not isinstance(raw, dict) or raw.get("schema") != "abutron.apex.fp_v9_demo.coverage_alerts.v1":
        return {"status": "UNAVAILABLE", "active": {}, "history": [], "armed": {}}
    active = raw.get("active", {})
    active = active if isinstance(active, dict) else {}
    clean = {}
    for key in EXPECTED:
        item = active.get(key)
        if not isinstance(item, dict) or item.get("type") != "LOST_13_OF_13":
            continue
        names = item.get("missing_symbols", [])
        clean[key] = {
            "id": str(item.get("id", ""))[:32], "type": "LOST_13_OF_13",
            "raised_at_utc": str(item.get("raised_at_utc", ""))[:42],
            "reason_code": str(item.get("reason_code", ""))[:75],
            "reason": str(item.get("reason", ""))[:140],
            "missing_symbols": [str(x)[:20] for x in names[:13]] if isinstance(names, list) else [],
        }
    history = raw.get("history", [])
    items = []
    for item in (history[:12] if isinstance(history, list) else []):
        if not isinstance(item, dict) or item.get("account") not in EXPECTED:
            continue
        if item.get("type") not in ("FIRST_13_OF_13", "LOST_13_OF_13", "RECOVERED_13_OF_13"):
            continue
        items.append({"id": str(item.get("id", ""))[:32],
                      "account": item["account"], "type": item["type"],
                      "at_utc": str(item.get("at_utc", ""))[:42]})
    armed = raw.get("armed", {})
    if not isinstance(armed, dict):
        armed = {}
    return {"status": "ACTIVE" if clean else "CLEAR", "active": clean,
            "history": items, "armed": {k: armed.get(k) is True for k in EXPECTED}}

def current(now=None, source=SOURCE):
    now = datetime.now(timezone.utc).timestamp() if now is None else now
    try:
        if source.is_symlink():
            return unavailable("PUBLISHED_STATUS_UNTRUSTED")
        st = source.stat()
        if (not stat.S_ISREG(st.st_mode)
                or st.st_size > 40000 or st.st_size < 100
                or st.st_uid != 0 or (st.st_mode & 0o022)):
            return unavailable("PUBLISHED_STATUS_UNTRUSTED")
        data = json.loads(source.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("schema") != SCHEMA:
            return unavailable("PUBLISHED_STATUS_SCHEMA_INVALID")
        instant = datetime.fromisoformat(data["checked_at_utc"].replace("Z", "+00:00"))
        if instant.tzinfo is None or not -10 <= now - instant.timestamp() <= 145:
            return unavailable("PUBLISHED_STATUS_STALE")
        if (data.get("status") not in ALLOWED_STATUS
                or data.get("environment") != "DEMO"
                or data.get("broker") != "FP Markets"
                or data.get("ready_for_order_execution") is not False
                or data.get("orders_submitted_by_monitor") != 0):
            return unavailable("PUBLISHED_STATUS_INVALID")
        if data.get("available") is not True:
            result = unavailable(str(data.get("reason_code", "INFERENCE_UNVERIFIED"))[:75])
            result["coverage_alerts"] = safe_alerts(data)
            return result
        accounts = data.get("accounts")
        if not isinstance(accounts, dict) or set(accounts) != EXPECTED:
            return unavailable("PUBLISHED_ACCOUNTS_INVALID")
        for key, item in accounts.items():
            if (not isinstance(item, dict)
                    or item.get("label") != "FP DEMO " + key
                    or type(item.get("symbols_current")) is not int
                    or not 0 <= item["symbols_current"] <= 13
                    or item.get("symbols_required") != 13
                    or item.get("status") not in (
                        "COMPLETE_13_OF_13", "PARTIAL_INFERENCE",
                        "BROKER_FEED_COMPLETE_13_OF_13", "BROKER_FEED_PARTIAL",
                        "FEED_ONLY_UNVERIFIED")
                    or not isinstance(item.get("reasons"), list)
                    or len(item["reasons"]) > 13):
                return unavailable("PUBLISHED_ACCOUNT_STATUS_INVALID")
        result = {
            "available": True, "status": data["status"], "broker": "FP Markets",
            "environment": "DEMO", "checked_at_utc": data["checked_at_utc"],
            "inference_generated_utc": data.get("inference_generated_utc"),
            "accounts": accounts,
            "ready_for_order_execution": False,
            "coverage_alerts": safe_alerts(data),
        }
        if data.get("all_demo_feeds_complete") is True:
            result["all_demo_feeds_complete"] = True
        elif data.get("all_demo_feeds_complete") is False:
            result["all_demo_feeds_complete"] = False
        feeds = data.get("demo_feed_accounts")
        if feeds == ["0512", "1622", "1636", "2582"]:
            result["demo_feed_accounts"] = list(feeds)
        return result
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return unavailable("PUBLISHED_STATUS_UNAVAILABLE")
