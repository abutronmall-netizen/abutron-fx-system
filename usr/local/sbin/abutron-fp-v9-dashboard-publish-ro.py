#!/usr/bin/env python3
"""Publish limited FP DEMO V9 coverage for the authenticated APEX operator UI.
No order, broker API, CRM, risk or terminal write paths.
"""
from __future__ import annotations
import datetime as dt
import grp
import json
import os
import re
import stat
import tempfile
import time
from pathlib import Path
from abutron_fp_v9_alert_logic import enrich, safe_previous

MONITOR = Path("/var/lib/abutron-v9-brain/monitor/fp-demo-13of13-latest.json")
COLLECTOR = Path("/var/lib/abutron-fpmarkets-feed/summary.json")
OUTPUT = Path("/var/lib/apex/operator-live/fp-v9-demo-readiness.json")
ACCOUNTS = {
    "0512": "35b81a287b6a030f2f46ff426b135e6c",
    "1636": "80cf848587fcec6311dd93560c1c46c6",
}
ALL = {
    "AUDUSD", "EURUSD", "GBPUSD", "NZDUSD", "USDCHF", "USDJPY",
    "BTCUSD", "XAUUSD", "USOIL", "US30", "SP500", "US100", "GER40",
}

def read_root_json(path, maximum=300000):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o022:
            raise ValueError("UNTRUSTED_SOURCE_PERMISSIONS")
        if not (40 < st.st_size < maximum):
            raise ValueError("INVALID_SOURCE_SIZE")
        raw = os.read(fd, maximum)
        st2 = os.fstat(fd)
        if len(raw) != st.st_size or (st.st_ino, st.st_mtime_ns, st.st_size) != (
                st2.st_ino, st2.st_mtime_ns, st2.st_size):
            raise ValueError("SOURCE_CHANGED_DURING_READ")
        return json.loads(raw)
    finally:
        os.close(fd)

def age(value, now):
    if not isinstance(value, str):
        raise ValueError("SOURCE_TIMESTAMP_MISSING")
    instant = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if instant.tzinfo is None:
        raise ValueError("SOURCE_TIMEZONE_MISSING")
    elapsed = now - instant.timestamp()
    if not -10 <= elapsed <= 160:
        raise ValueError("SOURCE_STALE")
    return round(elapsed, 1)

def build(now):
    out = {
        "schema": "abutron.apex.operator.fp_v9_demo_readiness.v1",
        "checked_at_utc": dt.datetime.fromtimestamp(now, dt.timezone.utc).isoformat(),
        "broker": "FP Markets",
        "environment": "DEMO",
        "status": "UNVERIFIED",
        "ready_for_order_execution": False,
        "orders_submitted_by_monitor": 0,
        "accounts": {},
    }
    try:
        m = read_root_json(MONITOR)
        f = read_root_json(COLLECTOR, <num>)
        if m.get("schema") != "abutron.v9.fpmarkets.demo.13of13.monitor.v1":
            raise ValueError("MONITOR_SCHEMA_INVALID")
        if f.get("schema") != "abutron.fpmarkets.feed.readonly.v1":
            raise ValueError("BROKER_COLLECTOR_SCHEMA_INVALID")
        age(m.get("checked_at_utc"), now)
        age(f.get("checked_at_utc"), now)
        if f.get("orders_submitted") != 0 or f.get("execution_enabled") is not False:
            raise ValueError("COLLECTOR_NOT_READ_ONLY")
        reports = f.get("connections")
        if not isinstance(reports, list):
            raise ValueError("BROKER_ACCOUNT_LIST_MISSING")
        by_connection = {
            x["connection_id"]: x for x in reports
            if isinstance(x, dict) and x.get("connection_id") in ACCOUNTS.values()
        }
        if set(by_connection) != set(ACCOUNTS.values()):
            raise ValueError("BROKER_ACCOUNTS_MISSING")
        monitored = m.get("accounts")
        if not isinstance(monitored, dict) or set(monitored) != set(ACCOUNTS):
            raise ValueError("MONITOR_ACCOUNTS_MISSING")
        if m.get("status") not in (
            "COMPLETE_13_OF_13", "PARTIAL_INFERENCE", "INFERENCE_UNVERIFIED"
        ):
            raise ValueError("MONITOR_STATUS_INVALID")
        if m.get("status") == "INFERENCE_UNVERIFIED":
            raise ValueError("V9_INFERENCE_UNVERIFIED")
        age(m.get("inference_generated_utc"), now)
        for suffix, cid in ACCOUNTS.items():
            a = monitored[suffix]
            c = by_connection[cid]
            age(c.get("checked_at_utc"), now)
            if c.get("mode") != "DEMO" or c.get("broker") != "FP Markets":
                raise ValueError("BROKER_ACCOUNT_SCOPE_MISMATCH")
            if c.get("orders_submitted") != 0 or c.get("execution_enabled") is not False:
                raise ValueError("BROKER_ACCOUNT_NOT_READ_ONLY")
            count = a.get("symbols_current")
            missing = a.get("missing")
            if (type(count) is not int or not (0 <= count <= 13)
                    or type(missing) is not list or set(missing) - ALL
                    or len(set(missing)) != len(missing)
                    or len(missing) != 13 - count
                    or a.get("symbols_required") != 13):
                raise ValueError("INFERENCE_COUNTS_INVALID")
            certified = a.get("scope_certified") is True
            if certified != (count == 13):
                raise ValueError("INFERENCE_CERTIFICATION_CONFLICT")
            stale = c.get("stale_or_unquoted_symbols")
            if not isinstance(stale, list) or any(x not in ALL for x in stale):
                raise ValueError("INVALID_BROKER_STALE_SYMBOLS")
            reasons = [{
                "symbol": symbol,
                "reason_code": (
                    "BROKER_QUOTE_MISSING_OR_STALE" if symbol in stale
                    else "INFERENCE_CANDLE_OR_QUOTE_UNVERIFIED"
                ),
                "reason": (
                    "Fresh authenticated broker quote missing or stale"
                    if symbol in stale else "Native quote or closed M5 evidence unavailable"
                ),
            } for symbol in sorted(missing)]
            # If the collector is incomplete, never display completed inference as certified.
            full_feed = (
                c.get("status") == "BROKER_NATIVE_DATA_COMPLETE"
                and c.get("fresh_quotes") == 13
                and c.get("timeframes_verified") == 78
            )
            fully_ready = certified and full_feed
            if certified and not full_feed:
                reasons = [{"symbol": "FEED", "reason_code": "BROKER_FEED_INCOMPLETE",
                            "reason": "Current broker feed not complete at 13/13"}]
            out["accounts"][suffix] = {
                "label": "FP DEMO " + suffix,
                "symbols_current": count if fully_ready or not certified else 0,
                "symbols_required": 13,
                "inference_certified": fully_ready,
                "status": "COMPLETE_13_OF_13" if fully_ready else "PARTIAL_INFERENCE",
                "missing": sorted(missing) if not certified else [],
                "reasons": reasons,
                "broker_fresh_quotes": c.get("fresh_quotes"),
                "broker_verified_timeframes": c.get("timeframes_verified"),
                "native_feed_status": c.get("status"),
                "broker_export_age_seconds": age(c.get("checked_at_utc"), now),
            }
        out["status"] = ("COMPLETE_13_OF_13"
                         if all(x["inference_certified"] for x in out["accounts"].values())
                         else "PARTIAL_INFERENCE")
        out["available"] = True
        out["inference_generated_utc"] = m["inference_generated_utc"]
        out["source_age_seconds"] = age(m["inference_generated_utc"], now)
    except (OSError, ValueError, TypeError, KeyError, OverflowError) as error:
        out["status"] = "UNVERIFIED"
        out["available"] = False
        out["accounts"] = {}
        out["reason_code"] = str(error)[:75] if isinstance(error, ValueError) else "SOURCE_UNAVAILABLE"
    return out

def atomic_publish(result):
    # This directory is already private to the operator group.
    st = OUTPUT.parent.stat()
    if not stat.S_ISDIR(st.st_mode):
        raise ValueError("OPERATOR_DIRECTORY_MISSING")
    fd, path = tempfile.mkstemp(prefix=".fp-v9-ui-", dir=str(OUTPUT.parent))
    try:
        os.fchmod(fd, 0o640)
        os.fchown(fd, 0, grp.getgrnam("apexagent").gr_gid)
        with os.fdopen(fd, "w") as stream:
            json.dump(result, stream, sort_keys=True, separators=(",", ":"),
                      allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(path, OUTPUT)
    finally:
        if os.path.lexists(path):
            os.unlink(path)


FEED_ONLY = {
    "1622": "14eef404262094655b2040c8ced86a53",
    "2582": "6c396441ac5d4b76b2f1ffaf2951beb3",
}
CHIP_OUTPUT = Path("/var/lib/apex/operator-live/fp-v9-operator-chip.json")
CHIP_SCHEMA = "abutron.apex.operator.fp_v9_status_chip.v1"
WRITER_LABELS = {
    "5f7d5a7c5084ae21a66c94808f6a6af3524ebe07c776f11c8edef49bb018e42a": "v1.14",
}
CHIP_ENV_KEYS = {
    "ABUTRON_EQ_MAX_TRADES_DAY",
    "ABUTRON_EQ_MAX_TRADES_SINCE_UTC",
    "ABUTRON_VP_CVD_ENFORCE",
    "ABUTRON_VP_ENFORCE",
    "ABUTRON_CVD_ENFORCE",
    "ABUTRON_EQ_FX_BLOCK_HOURS",
    "ABUTRON_EQ_FX_BLOCK_START",
    "ABUTRON_EQ_FX_BLOCK_END",
    "ABUTRON_EQ_LOCAL_TZ",
    "ABUTRON_EQ_ASIA_THIN_SESSION",
    "ABUTRON_EQ_ASIA_THIN_SYMBOLS",
    "ABUTRON_EQ_ASIA_THIN_START",
    "ABUTRON_EQ_ASIA_THIN_END",
    "ABUTRON_EQ_ASIA_THIN_TZ",
    "ABUTRON_WATCH_ONLY_SYMBOLS",
}
DEMO_SUFFIXES = ("0512", "1622", "1636", "2582")


def soft_age(value, now, maximum=180):
    try:
        return age(value, now) if False else _age_window(value, now, maximum)
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def _age_window(value, now, maximum):
    if not isinstance(value, str):
        raise ValueError("SOURCE_TIMESTAMP_MISSING")
    instant = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if instant.tzinfo is None:
        raise ValueError("SOURCE_TIMEZONE_MISSING")
    elapsed = now - instant.timestamp()
    if not -10 <= elapsed <= maximum:
        raise ValueError("SOURCE_STALE")
    return round(elapsed, 1)


def attach_feed_only(outcome, now):
    """Add DEMO 1622/2582 from the collector after alert enrich().
    Never attach live connections. Does not change inference status.
    """
    accounts = outcome.setdefault("accounts", {})
    by = {}
    try:
        feed = read_root_json(COLLECTOR, <num>)
        reports = feed.get("connections") if isinstance(feed, dict) else []
        if isinstance(reports, list):
            by = {
                x.get("connection_id"): x
                for x in reports
                if isinstance(x, dict) and x.get("connection_id") in FEED_ONLY.values()
            }
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        by = {}
    for suffix, cid in FEED_ONLY.items():
        conn = by.get(cid)
        if (not isinstance(conn, dict) or conn.get("mode") != "DEMO"
                or conn.get("broker") != "FP Markets"):
            accounts[suffix] = {
                "label": "FP DEMO " + suffix,
                "symbols_current": 0,
                "symbols_required": 13,
                "inference_certified": False,
                "inference_monitor": False,
                "broker_feed_complete": False,
                "status": "FEED_ONLY_UNVERIFIED",
                "missing": [],
                "reasons": [{
                    "symbol": "FEED",
                    "reason_code": "FEED_ONLY_UNAVAILABLE",
                    "reason": "Broker-native research feed for this DEMO is unavailable",
                }],
                "broker_fresh_quotes": None,
                "broker_verified_timeframes": None,
                "native_feed_status": "UNAVAILABLE",
            }
            continue
        export_age = soft_age(conn.get("checked_at_utc"), now, 180)
        full = (
            conn.get("status") == "BROKER_NATIVE_DATA_COMPLETE"
            and conn.get("fresh_quotes") == 13
            and conn.get("timeframes_verified") == 78
            and export_age is not None
        )
        quotes = conn.get("fresh_quotes")
        accounts[suffix] = {
            "label": "FP DEMO " + suffix,
            "symbols_current": 13 if full else (quotes if type(quotes) is int else 0),
            "symbols_required": 13,
            "inference_certified": False,
            "inference_monitor": False,
            "broker_feed_complete": full,
            "status": ("BROKER_FEED_COMPLETE_13_OF_13" if full else "BROKER_FEED_PARTIAL"),
            "missing": [],
            "reasons": ([] if full else [{
                "symbol": "FEED",
                "reason_code": "BROKER_FEED_INCOMPLETE",
                "reason": "Current broker research feed not complete at 13/13",
            }]),
            "broker_fresh_quotes": quotes,
            "broker_verified_timeframes": conn.get("timeframes_verified"),
            "native_feed_status": conn.get("status"),
            "broker_export_age_seconds": export_age,
        }
    for suffix in ACCOUNTS:
        acc = accounts.get(suffix)
        if not isinstance(acc, dict):
            continue
        acc["inference_monitor"] = True
        acc["broker_feed_complete"] = bool(
            acc.get("broker_fresh_quotes") == 13
            and acc.get("broker_verified_timeframes") == 78
        )
    outcome["demo_feed_accounts"] = list(DEMO_SUFFIXES)
    outcome["all_demo_feeds_complete"] = all(
        isinstance(accounts.get(s), dict) and accounts[s].get("broker_feed_complete")
        for s in DEMO_SUFFIXES
    )
    return outcome


def _dropin_env(suffix):
    folder = Path(f"/etc/systemd/system/abutron-v9-production-fp-{suffix}.service.d")
    values = {}
    if not folder.is_dir():
        return values
    for conf in sorted(folder.glob("*.conf")):
        try:
            text = conf.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            if not line.startswith("Environment="):
                continue
            payload = line[len("Environment="):]
            if "=" not in payload:
                continue
            key, val = payload.split("=", 1)
            if key in CHIP_ENV_KEYS:
                if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
                    val = val[1:-1]
                values[key] = val
    return values


def _flag(value):
    return str(value).strip() in {"1", "true", "TRUE", "yes", "on", "ON"}


def _tail_entries_today(path, now, since_utc):
    """Read only the last 64KiB of the decisions log; return latest entries_today."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != 0:
            return None
        size = st.st_size
        start = size - 65536 if size > 65536 else 0
        os.lseek(fd, start, os.SEEK_SET)
        raw = os.read(fd, 65536)
    finally:
        os.close(fd)
    text = raw.decode("utf-8", "replace")
    latest = None
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except (ValueError, TypeError):
            continue
        if not isinstance(obj, dict) or obj.get("event") != "DECISION":
            continue
        counters = obj.get("counters")
        if not isinstance(counters, dict):
            continue
        count = counters.get("entries_today")
        if type(count) is not int or not (0 <= count <= 1000):
            continue
        latest = count
    return latest


def _status_writer(suffix):
    path = Path(f"/var/lib/abutron-v9-production-fp-{suffix}/status.json")
    try:
        data = read_root_json(path, 8000)
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return None, None
    if not isinstance(data, dict):
        return None, None
    sha = data.get("native_writer_ex5_sha")
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
        sha = None
    checked = data.get("checked_utc") if isinstance(data.get("checked_utc"), str) else None
    return sha, checked


def build_operator_chip(now):
    trades = {}
    writer_sha = None
    writer_checked = None
    env = _dropin_env("1622") or _dropin_env("0512")
    for suffix in DEMO_SUFFIXES:
        values = _dropin_env(suffix)
        since = values.get("ABUTRON_EQ_MAX_TRADES_SINCE_UTC") or env.get("ABUTRON_EQ_MAX_TRADES_SINCE_UTC")
        log = Path(f"/var/lib/abutron-v9-production-fp-{suffix}/entry-quality-decisions.jsonl")
        trades[suffix] = _tail_entries_today(log, now, since)
        sha, checked = _status_writer(suffix)
        if sha and writer_sha is None:
            writer_sha = sha
            writer_checked = checked
        elif sha and writer_sha and sha != writer_sha:
            # Keep the sha; label still maps if known. Prefer majority later.
            pass
    cap_raw = env.get("ABUTRON_EQ_MAX_TRADES_DAY", "12")
    try:
        cap = int(cap_raw)
    except (TypeError, ValueError):
        cap = None
    watch = [x for x in str(env.get("ABUTRON_WATCH_ONLY_SYMBOLS") or "").split(",") if x]
    asia_symbols = [x for x in str(env.get("ABUTRON_EQ_ASIA_THIN_SYMBOLS") or "").split(",") if x]
    chip = {
        "schema": CHIP_SCHEMA,
        "available": True,
        "checked_at_utc": dt.datetime.fromtimestamp(now, dt.timezone.utc).isoformat(),
        "writer": {
            "sha256": writer_sha,
            "sha256_prefix": (writer_sha[:16] if writer_sha else None),
            "label": WRITER_LABELS.get(writer_sha, "unknown"),
            "source_checked_utc": writer_checked,
        },
        "cap": cap,
        "reset_since_utc": env.get("ABUTRON_EQ_MAX_TRADES_SINCE_UTC"),
        "trades_since_reset": trades,
        "vp_cvd_enforce": _flag(env.get("ABUTRON_VP_CVD_ENFORCE")),
        "fx_late_block": {
            "enabled": _flag(env.get("ABUTRON_EQ_FX_BLOCK_HOURS")),
            "start": env.get("ABUTRON_EQ_FX_BLOCK_START"),
            "end": env.get("ABUTRON_EQ_FX_BLOCK_END"),
            "tz": env.get("ABUTRON_EQ_LOCAL_TZ") or "Africa/Johannesburg",
        },
        "asia_filter": {
            "enabled": _flag(env.get("ABUTRON_EQ_ASIA_THIN_SESSION")),
            "symbols": asia_symbols,
            "start": env.get("ABUTRON_EQ_ASIA_THIN_START"),
            "end": env.get("ABUTRON_EQ_ASIA_THIN_END"),
            "tz": env.get("ABUTRON_EQ_ASIA_THIN_TZ") or "Africa/Johannesburg",
        },
        "watch_only_symbols": watch or ["XTIUSD"],
    }
    return chip


def atomic_publish_chip(result):
    st = CHIP_OUTPUT.parent.stat()
    if not stat.S_ISDIR(st.st_mode):
        raise ValueError("OPERATOR_DIRECTORY_MISSING")
    fd, path = tempfile.mkstemp(prefix=".fp-v9-chip-", dir=str(CHIP_OUTPUT.parent))
    try:
        os.fchmod(fd, 0o640)
        os.fchown(fd, 0, grp.getgrnam("apexagent").gr_gid)
        with os.fdopen(fd, "w") as stream:
            json.dump(result, stream, sort_keys=True, separators=(",", ":"),
                      allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(path, CHIP_OUTPUT)
    finally:
        if os.path.lexists(path):
            os.unlink(path)


if __name__ == "__main__":
    now = time.time()
    outcome, transitions = enrich(build(now), safe_previous(OUTPUT), now)
    attach_feed_only(outcome, now)
    atomic_publish(outcome)
    try:
        atomic_publish_chip(build_operator_chip(now))
        print("FP_V9_OPERATOR_CHIP_PUBLISHED", "OK", "NO_ORDERS", flush=True)
    except Exception as error:
        print("FP_V9_OPERATOR_CHIP_PUBLISH_FAILED", type(error).__name__, "NO_ORDERS", flush=True)
    try:
        from abutron_fp_v9_ops_snapshot import publish as publish_ops
        publish_ops()
        print("FP_V9_OPS_SNAPSHOT_PUBLISHED", "OK", "NO_ORDERS", flush=True)
    except Exception as error:
        print("FP_V9_OPS_SNAPSHOT_PUBLISH_FAILED", type(error).__name__, "NO_ORDERS", flush=True)
    for event in transitions:
        print("FP_V9_COVERAGE_EVENT", event["type"], event["account"],
              event["id"], "NO_BROKER_ORDERS", flush=True)
    print("FP_V9_APEX_READINESS_PUBLISHED", outcome["status"],
          {k: x["symbols_current"] for k, x in outcome.get("accounts", {}).items()},
          outcome.get("reason_code", ""), "NO_ORDERS", flush=True)
