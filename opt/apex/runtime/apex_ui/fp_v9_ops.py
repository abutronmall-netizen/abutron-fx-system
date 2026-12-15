"""Read the published FP V9 operations snapshot for the operator UI."""
from __future__ import annotations
import json
import stat
from datetime import datetime, timezone
from pathlib import Path

SOURCE = Path("/var/lib/apex/operator-live/fp-v9-ops-snapshot.json")
SCHEMA = "abutron.apex.operator.fp_v9_ops.v1"
EXPECTED = ("0512", "1622", "1636", "2582")


def unavailable(code: str) -> dict:
    return {
        "schema": SCHEMA,
        "available": False,
        "reason_code": code,
        "timezone": "Africa/Johannesburg",
        "accounts": {},
    }


def current(now=None, source=SOURCE):
    now = datetime.now(timezone.utc).timestamp() if now is None else now
    try:
        if source.is_symlink():
            return unavailable("OPS_SNAPSHOT_UNTRUSTED")
        st = source.stat()
        if (not stat.S_ISREG(st.st_mode)
                or st.st_size > 200_000 or st.st_size < 80
                or st.st_uid != 0 or (st.st_mode & 0o022)):
            return unavailable("OPS_SNAPSHOT_UNTRUSTED")
        data = json.loads(source.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("schema") != SCHEMA:
            return unavailable("OPS_SNAPSHOT_SCHEMA_INVALID")
        checked = data.get("checked_at_utc")
        instant = datetime.fromisoformat(str(checked).replace("Z", "+00:00"))
        if instant.tzinfo is None or not -15 <= now - instant.timestamp() <= 180:
            return unavailable("OPS_SNAPSHOT_STALE")
        if data.get("available") is not True:
            return unavailable(str(data.get("reason_code") or "OPS_SNAPSHOT_UNAVAILABLE")[:75])
        accounts = data.get("accounts")
        if not isinstance(accounts, dict) or any(k not in accounts for k in EXPECTED):
            return unavailable("OPS_SNAPSHOT_ACCOUNTS_INVALID")
        # Pass through the already-sanitized published document.
        return data
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return unavailable("OPS_SNAPSHOT_UNAVAILABLE")
