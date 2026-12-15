#!/usr/bin/env python3
"""Publish a sanitized FP DEMO V9 operations snapshot for the APEX UI.

Root-only readers of runner logs and MT5 history; no order or CRM writes.
"""
from __future__ import annotations

import collections
import datetime as dt
import grp
import json
import os
import stat
import subprocess
import tempfile
from pathlib import Path
from zoneinfo import ZoneInfo

SAST = ZoneInfo("Africa/Johannesburg")
SCHEMA = "abutron.apex.operator.fp_v9_ops.v1"
OUTPUT = Path("/var/lib/apex/operator-live/fp-v9-ops-snapshot.json")
CHIP = Path("/var/lib/apex/operator-live/fp-v9-operator-chip.json")
READY = Path("/var/lib/apex/operator-live/fp-v9-demo-readiness.json")
NATIVE = Path("/var/lib/apex/operator-live/native-status.json")
HEALTH = Path("/var/lib/abutron-unified-decision/ui-health.json")
DEMO = ("0512", "1622", "1636", "2582")
HISTORY = {
    "0512": Path("/var/lib/apex/operator-live/fp-native-history.json"),
    "1622": Path("/var/lib/apex/operator-live/fp-market-account-14eef404262094655b2040c8ced86a53.json"),  # placeholder overwritten below
}
# correct history map
HISTORY = {
    "0512": Path("/var/lib/apex/operator-live/fp-native-history.json"),
    "1622": Path("/var/lib/apex/operator-live/fp-native-history-account-14eef404262094655b2040c8ced86a53.json"),
    "1636": Path("/var/lib/apex/operator-live/fp-native-history-account-80cf848587fcec6311dd93560c1c46c6.json"),
    "2582": Path("/var/lib/apex/operator-live/fp-native-history-account-6c396441ac5d4b76b2f1ffaf2951beb3.json"),
}
STATUS = {s: Path(f"/var/lib/abutron-v9-production-fp-{s}/status.json") for s in DEMO}
DECISIONS = {s: Path(f"/var/lib/abutron-v9-production-fp-{s}/entry-quality-decisions.jsonl") for s in DEMO}
SERVICES = [
    "apex-homepage.service",
    "caddy.service",
    "abutron-fp-v9-13of13-watch-ro.timer",
    "abutron-v9-production-fp-0512.timer",
    "abutron-v9-production-fp-1622.timer",
    "abutron-v9-production-fp-1636.timer",
    "abutron-v9-production-fp-2582.timer",
]
RUNNERS = [
    "abutron-v9-production-fp-0512.service",
    "abutron-v9-production-fp-1622.service",
    "abutron-v9-production-fp-1636.service",
    "abutron-v9-production-fp-2582.service",
]
WRITER_LABELS = {
    "5f7d5a7c5084ae21a66c94808f6a6af3524ebe07c776f11c8edef49bb018e42a": "v1.14",
}


def _sast(ts) -> str | None:
    try:
        if isinstance(ts, (int, float)):
            instant = dt.datetime.fromtimestamp(ts, dt.timezone.utc)
        else:
            instant = dt.datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
            if instant.tzinfo is None:
                return None
        return instant.astimezone(SAST).strftime("%Y-%m-%d %H:%M:%S SAST")
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def _read_json(path: Path, maximum: int, uid_must_be_root: bool = True):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None
        if uid_must_be_root and st.st_uid != 0:
            return None
        if st.st_mode & 0o022:
            return None
        if not (20 < st.st_size < maximum):
            return None
        raw = os.read(fd, maximum)
        return json.loads(raw)
    except (OSError, ValueError, TypeError):
        return None
    finally:
        os.close(fd)


def _fnum(*values):
    for v in values:
        if isinstance(v, bool):
            continue
        if isinstance(v, (int, float)):
            return float(v)
        if isinstance(v, str):
            try:
                return float(v)
            except ValueError:
                continue
    return None


def _open_trades(positions):
    rows = []
    if not isinstance(positions, list):
        return rows, 0.0
    floating = 0.0
    for p in positions[:20]:
        if not isinstance(p, dict):
            continue
        symbol = str(p.get("symbol") or p.get("broker_symbol") or "")[:32]
        side = str(p.get("side") or p.get("type") or p.get("position_side") or "")[:12]
        entry = _fnum(p.get("price_open"), p.get("open_price"), p.get("entry_price"),
                      p.get("price_open_usd"), p.get("price"))
        sl = _fnum(p.get("sl"), p.get("stop_loss"), p.get("sl_price"), p.get("stop_loss_price"))
        tp = _fnum(p.get("tp"), p.get("take_profit"), p.get("tp_price"), p.get("take_profit_price"))
        pnl = _fnum(p.get("profit_usd"), p.get("profit"), p.get("floating_profit_usd"),
                    p.get("unrealized_profit_usd"), p.get("pnl"))
        volume = _fnum(p.get("volume"), p.get("lots"), p.get("volume_lots"))
        opened = p.get("time_utc") or p.get("open_time_utc") or p.get("time")
        if pnl is not None:
            floating += pnl
        rows.append({
            "symbol": symbol,
            "side": side,
            "entry": entry,
            "sl": sl,
            "tp": tp,
            "floating_pnl_usd": pnl,
            "volume": volume,
            "opened_at_sast": _sast(opened) if opened is not None else None,
        })
    return rows, round(floating, 2)


def _today_realized(deals, today, since_ts):
    realized = 0.0
    closed = 0
    if not isinstance(deals, list):
        return 0.0, 0
    for d in deals:
        if not isinstance(d, dict):
            continue
        if str(d.get("entry") or "").upper() != "OUT":
            continue
        ts = d.get("time_utc") or d.get("time")
        try:
            instant = dt.datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
            if instant.tzinfo is None:
                continue
            local = instant.astimezone(SAST)
        except (ValueError, TypeError, OverflowError):
            continue
        if local.date() != today:
            continue
        pnl = _fnum(d.get("net_cashflow_usd"), d.get("profit_usd"), d.get("profit"))
        if pnl is None:
            continue
        realized += pnl
        closed += 1
    return round(realized, 2), closed


def _tail_blocks(path: Path, since_ts: float):
    counts = collections.Counter()
    blocked = 0
    seen = 0
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return {"window": "unavailable", "blocked_decisions": 0, "by_reason": {},
                "vp_location_block": 0, "cvd_divergence_block": 0}
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != 0:
            return {"window": "unavailable", "blocked_decisions": 0, "by_reason": {},
                    "vp_location_block": 0, "cvd_divergence_block": 0}
        size = st.st_size
        start = size - 262144 if size > 262144 else 0
        os.lseek(fd, start, os.SEEK_SET)
        raw = os.read(fd, 262144)
    finally:
        os.close(fd)
    for line in raw.decode("utf-8", "replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except (ValueError, TypeError):
            continue
        if not isinstance(obj, dict) or obj.get("event") != "DECISION":
            continue
        ts = obj.get("ts_utc")
        try:
            instant = dt.datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
        except (ValueError, TypeError, OverflowError):
            continue
        if instant < since_ts:
            continue
        seen += 1
        if obj.get("blocked") is not True:
            continue
        blocked += 1
        reasons = obj.get("reasons")
        codes = []
        if isinstance(reasons, list):
            codes = [str(x)[:80] for x in reasons if isinstance(x, str)]
        elif isinstance(reasons, str):
            codes = [reasons[:80]]
        if not codes:
            codes = ["UNSPECIFIED"]
        for c in codes:
            counts[c] += 1
    by = dict(counts.most_common(12))
    return {
        "window": "last 6 hours in recent decision log",
        "blocked_decisions": blocked,
        "decisions_seen": seen,
        "by_reason": by,
        "vp_location_block": int(counts.get("VP_LOCATION_BLOCK", 0)),
        "cvd_divergence_block": int(counts.get("CVD_DIVERGENCE_BLOCK", 0)),
    }


def _svc_label(unit: str) -> str:
    return unit.replace(".service", "").replace(".timer", " (timer)")


def _unit_result(unit: str) -> str:
    try:
        p = subprocess.run(
            ["/usr/bin/systemctl", "show", unit, "-p", "Result", "-p", "ExecMainStatus",
             "-p", "ActiveState", "--no-pager"],
            capture_output=True, text=True, timeout=2, check=False,
        )
        fields = {}
        for line in p.stdout.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                fields[k] = v
        result = fields.get("Result") or "unknown"
        status = fields.get("ExecMainStatus") or ""
        state = fields.get("ActiveState") or ""
        if result == "success" and status in ("", "0"):
            return "success"
        return f"{result}:{status or state}"
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"


def _service_state(unit: str) -> str:
    try:
        p = subprocess.run(
            ["/usr/bin/systemctl", "is-active", unit],
            capture_output=True, text=True, timeout=2, check=False,
        )
        text = p.stdout.strip()
        return text if text in ("active", "inactive", "activating", "failed", "deactivating") else "unknown"
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"


def build(now: float | None = None) -> dict:
    now = time_now() if now is None else now
    checked_utc = dt.datetime.fromtimestamp(now, dt.timezone.utc).isoformat()
    today = dt.datetime.fromtimestamp(now, SAST).date()
    since_blocks = now - 6 * 3600
    chip = _read_json(CHIP, 8000) or {}
    ready = _read_json(READY, 50000) or {}
    native = _read_json(NATIVE, 80000) or {}
    switches = {}
    for row in ((native.get("account_execution") or {}).get("accounts") or []):
        if not isinstance(row, dict):
            continue
        suffix = str(row.get("account_suffix") or "")
        if suffix in DEMO and row.get("broker") == "FP Markets" and row.get("environment") == "DEMO":
            switches[suffix] = {
                "connected": row.get("broker_connected") is True,
                "switch_requested": row.get("crm_requested_on") is True,
                "switch_effective": row.get("crm_effective_on") is True,
                "execution_status": str(row.get("status") or "")[:80],
            }
    health_doc = _read_json(HEALTH, 32000)
    health_available = isinstance(health_doc, dict) and health_doc.get("schema") == "abutron.apex.runtime_health.readonly.v1"
    writer = chip.get("writer") if isinstance(chip.get("writer"), dict) else {}
    accounts = {}
    for suffix in DEMO:
        hist = _read_json(HISTORY[suffix], 800_000)
        st = _read_json(STATUS[suffix], 8000)
        ready_acc = ((ready.get("accounts") or {}).get(suffix) or {})
        open_trades, floating = [], 0.0
        realized, closed = 0.0, 0
        env_ok = False
        if isinstance(hist, dict) and hist.get("environment") == "DEMO" and hist.get("broker") == "FP Markets":
            masked = str(hist.get("account_masked") or "")
            if suffix in masked or masked.endswith(suffix):
                env_ok = True
                open_trades, computed = _open_trades(hist.get("positions") or [])
                floating = _fnum(hist.get("account_floating_profit_usd"), computed) or computed
                realized, closed = _today_realized(hist.get("trade_deals") or [], today, None)
        sw = switches.get(suffix) or {
            "connected": None,
            "switch_requested": None,
            "switch_effective": None,
            "execution_status": "UNAVAILABLE",
        }
        if sw["connected"] is None and isinstance(st, dict) and "crm_account_connected" in st:
            sw = dict(sw)
            sw["connected"] = st.get("crm_account_connected") is True
            if sw["execution_status"] == "UNAVAILABLE":
                sw["execution_status"] = "CONNECTED_FROM_RUNNER_STATUS" if sw["connected"] else "NOT_CONNECTED_IN_RUNNER_STATUS"
        sha = st.get("native_writer_ex5_sha") if isinstance(st, dict) else None
        if not isinstance(sha, str) or len(sha) != 64:
            sha = writer.get("sha256")
        accounts[suffix] = {
            "label": "FP DEMO " + suffix,
            "history_available": env_ok,
            "open_trades": open_trades,
            "open_count": len(open_trades),
            "floating_pnl_usd": floating,
            "today_realized_pnl_usd": realized,
            "today_closed_trades": closed,
            "today_sast": today.isoformat(),
            "trades_since_reset": ((chip.get("trades_since_reset") or {}).get(suffix)
                                   if isinstance(chip.get("trades_since_reset"), dict) else None),
            "cap": chip.get("cap") if isinstance(chip.get("cap"), int) else 12,
            "broker_fresh_quotes": ready_acc.get("broker_fresh_quotes"),
            "broker_verified_timeframes": ready_acc.get("broker_verified_timeframes"),
            "broker_feed_complete": ready_acc.get("broker_feed_complete") is True,
            "inference_certified": ready_acc.get("inference_certified") is True,
            "inference_monitor": ready_acc.get("inference_monitor") is True,
            "feed_status": ready_acc.get("status"),
            "connected": sw["connected"],
            "switch_requested": sw["switch_requested"],
            "switch_effective": sw["switch_effective"],
            "execution_status": sw["execution_status"],
            "last_run_status": (st.get("status") if isinstance(st, dict) else None),
            "last_run_reason": (str(st.get("dispatch_reason") or "")[:80] if isinstance(st, dict) else None),
            "last_run_at_utc": (st.get("checked_utc") if isinstance(st, dict) else None),
            "last_run_at_sast": _sast(st.get("checked_utc")) if isinstance(st, dict) else None,
            "writer_sha_prefix": (sha[:16] if isinstance(sha, str) and len(sha) >= 16 else None),
            "writer_label": WRITER_LABELS.get(sha, writer.get("label") or "unknown") if sha else writer.get("label"),
            "quotes_13_of_13": ready_acc.get("broker_fresh_quotes") == 13,
            "gate_blocks": _tail_blocks(DECISIONS[suffix], since_blocks),
            "history_generated_at_sast": _sast(hist.get("generated_at_utc")) if isinstance(hist, dict) else None,
        }
    return {
        "schema": SCHEMA,
        "available": True,
        "checked_at_utc": checked_utc,
        "checked_at_sast": _sast(now),
        "timezone": "Africa/Johannesburg",
        "cap": chip.get("cap") if isinstance(chip.get("cap"), int) else 12,
        "reset_since_utc": chip.get("reset_since_utc"),
        "reset_since_sast": _sast(chip.get("reset_since_utc")),
        "writer": {
            "sha256_prefix": writer.get("sha256_prefix"),
            "label": writer.get("label"),
        },
        "session_filters": {
            "vp_cvd_enforce": chip.get("vp_cvd_enforce") is True,
            "fx_late_block": chip.get("fx_late_block") if isinstance(chip.get("fx_late_block"), dict) else {},
            "asia_filter": chip.get("asia_filter") if isinstance(chip.get("asia_filter"), dict) else {},
            "watch_only_symbols": chip.get("watch_only_symbols") if isinstance(chip.get("watch_only_symbols"), list) else ["XTIUSD"],
        },
        "health": {
            "checked_at_sast": _sast(now),
            "services": { _svc_label(u): _service_state(u) for u in SERVICES },
            "runner_last_result": { _svc_label(u): _unit_result(u) for u in RUNNERS },
            "runtime_health_available": health_available,
        },
        "accounts": accounts,
        "all_demo_feeds_complete": ready.get("all_demo_feeds_complete") is True,
        "readiness_status": ready.get("status"),
    }


def time_now() -> float:
    import time
    return time.time()


def atomic_publish(result: dict) -> None:
    st = OUTPUT.parent.stat()
    if not stat.S_ISDIR(st.st_mode):
        raise ValueError("OPERATOR_DIRECTORY_MISSING")
    fd, path = tempfile.mkstemp(prefix=".fp-v9-ops-", dir=str(OUTPUT.parent))
    try:
        os.fchmod(fd, 0o640)
        os.fchown(fd, 0, grp.getgrnam("apexagent").gr_gid)
        with os.fdopen(fd, "w") as stream:
            json.dump(result, stream, sort_keys=True, separators=(",", ":"), allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(path, OUTPUT)
    finally:
        if os.path.lexists(path):
            os.unlink(path)


def publish() -> dict:
    result = build()
    atomic_publish(result)
    return result


if __name__ == "__main__":
    out = publish()
    print("FP_V9_OPS_SNAPSHOT_PUBLISHED", out.get("checked_at_sast"), "NO_ORDERS", flush=True)
