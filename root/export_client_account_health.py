#!/usr/bin/env python3
"""ABUTRON client account-health exporter (READ-ONLY).

Reads FP DEMO runner state (status.json, entry-quality-decisions.jsonl, native-events.jsonl)
and writes a small, client-safe summary per CRM connection id into
/var/lib/apex-signup/fp-account-health/<connection_id>.json for the client portal.

Never writes to runner dirs, never touches trading switches, CRM, MT5 or EA.
Output contains only plain-language categories (no thresholds, no strategy internals,
no logins, no personal data).
"""
from __future__ import annotations
import json, os, pwd, re, sqlite3, sys, tempfile, time
from datetime import datetime, timezone
from pathlib import Path

DB = "file:/var/lib/apex-signup/accounts.sqlite3?mode=ro"
OUT = Path("/var/lib/apex-signup/fp-account-health")
RUNNERS = Path("/var/lib")
SCHEMA = "abutron.client.account_health.readonly.v1"
WINDOW_S = 60 * 60          # recent-blocks window
TAIL_BYTES = 3_000_000
CID = re.compile(r"^[0-9a-f]{32}$")

# Plain-language categories, highest priority first.
CATEGORIES = [
    ("DAILY_TRADE_LIMIT", "Daily trade limit reached for this account. New trades resume on the next trading day.",
        lambda r: r == "MAX_TRADES_PER_DAY"),
    ("DAILY_LOSS_LIMIT", "Daily loss limit reached. The account is paused for new trades until the next trading day.",
        lambda r: r == "ACCOUNT_DAILY_LOSS_CAP"),
    ("SESSION_BLOCK", "Outside the allowed trading hours for this market (session block).",
        lambda r: r in ("FX_LATE_SESSION_BLOCK", "ASIA_THIN_SESSION")),
    ("WATCH_ONLY", "This market is watch-only for now, so no trades are placed on it.",
        lambda r: r == "WATCH_ONLY_SYMBOL"),
    ("MAX_OPEN_TRADES", "Maximum number of open trades reached, or a matching trade is already open.",
        lambda r: r.startswith("MAX_CONCURRENT") or r == "SAME_SYMBOL_SIDE_ALREADY_OPEN"),
    ("COOLING_DOWN", "Cooling down after a recent trade or recent losses on this market.",
        lambda r: r in ("SYMBOL_COOLDOWN",) or r.startswith("SIDE_BRAKE_") or r.startswith("TWO_STRIKES")),
    ("FILTER_BLOCKED", "Entry filter blocked the trade: market conditions did not confirm the setup.",
        lambda r: r in ("TREND_MISALIGNED", "HTF_TREND_V2_AGAINST", "CVD_DIVERGENCE_BLOCK", "VP_LOCATION_BLOCK")
                  or r.endswith("_BLOCK")),
    ("WAITING_FOR_DATA", "Waiting for fresh market data before trading.",
        lambda r: r.startswith("DATA_MISSING")),
]
LABEL = {k: t for k, t, _ in CATEGORIES}


def category(reasons):
    for key, _t, test in CATEGORIES:
        if any(test(str(r)) for r in reasons):
            return key
    return "FILTER_BLOCKED" if reasons else None


def tail_lines(path: Path, nbytes=TAIL_BYTES):
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - nbytes))
            data = fh.read()
    except OSError:
        return []
    lines = data.split(b"\n")
    if size > nbytes:
        lines = lines[1:]
    out = []
    for l in lines:
        if not l.strip():
            continue
        try:
            out.append(json.loads(l))
        except (ValueError, UnicodeDecodeError):
            continue
    return out


def ts(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).replace(microsecond=0).isoformat() if t else None


def summarise(rdir: Path, cid: str, now: float):
    st = json.loads((rdir / "status.json").read_text())
    checked = ts(st.get("checked_utc"))
    tag = cid[:4]
    blocks = {}
    latest = []
    last_decision = None
    for j in tail_lines(rdir / "entry-quality-decisions.jsonl"):
        if j.get("connection_tag") not in (None, tag):
            continue
        t = ts(j.get("ts_utc"))
        if t is None or now - t > WINDOW_S:
            continue
        ev = j.get("event")
        if ev == "WATCH_ONLY_HOLD":  # explicit watch-only hold event
            cat = "WATCH_ONLY"
        elif ev == "DECISION" and j.get("blocked") is True:
            cat = category(j.get("reasons") or [])
        else:
            if ev == "DECISION":
                last_decision = max(last_decision or 0, t)
            continue
        if not cat:
            continue
        last_decision = max(last_decision or 0, t)
        b = blocks.setdefault(cat, {"category": cat, "label": LABEL[cat], "count": 0, "last_at_utc": None})
        b["count"] += 1
        if b["last_at_utc"] is None or t > ts(b["last_at_utc"]):
            b["last_at_utc"] = iso(t)
        sym = str(j.get("symbol") or "")[:16]
        latest.append((t, sym, cat))
    latest.sort(reverse=True)
    seen, recent = set(), []
    for t, sym, cat in latest:
        if (sym, cat) in seen:
            continue
        seen.add((sym, cat))
        recent.append({"at_utc": iso(t), "symbol": sym, "category": cat, "label": LABEL[cat]})
        if len(recent) >= 6:
            break
    # Primary reason: hard stops (daily limits, session, watch-only) win if seen in the
    # last 15 minutes; otherwise the most frequent category in the last 15 minutes.
    recent15 = {}
    for t, _sym, cat in latest:
        if now - t <= 900:
            recent15[cat] = recent15.get(cat, 0) + 1
    primary = None
    for hard in ("DAILY_TRADE_LIMIT", "DAILY_LOSS_LIMIT", "SESSION_BLOCK"):
        if hard in recent15:
            primary = hard
            break
    if primary is None and recent15:
        primary = max(recent15.items(), key=lambda kv: kv[1])[0]
    blist = sorted(blocks.values(), key=lambda b: [k for k, _t, _f in CATEGORIES].index(b["category"]))
    return {
        "schema": SCHEMA,
        "connection_id": cid,
        "generated_at_utc": iso(now),
        "engine_checked_at_utc": iso(checked) if checked else None,
        "engine_attached": True,
        "engine_sees_account_connected": st.get("crm_account_connected") is True,
        "window_minutes": WINDOW_S // 60,
        "primary_reason": primary,
        "primary_label": LABEL.get(primary) if primary else None,
        "blocked_reasons": blist,
        "recent_blocked": recent,
        "orders_submitted_by_exporter": 0,
    }


def main():
    now = time.time()
    c = sqlite3.connect(DB, uri=True, timeout=10)
    c.execute("PRAGMA query_only=ON")
    rows = c.execute("""SELECT id,account_reference FROM apex_mt5_connections
        WHERE broker='FP Markets' AND environment='DEMO' AND broker_server='FPMarketsSC-Demo'""").fetchall()
    c.close()
    pw = pwd.getpwnam("apexsignup")
    OUT.mkdir(mode=0o700, exist_ok=True)
    os.chown(OUT, pw.pw_uid, pw.pw_gid)
    wrote = set()
    for cid, ref in rows:
        if not (isinstance(cid, str) and CID.fullmatch(cid) and isinstance(ref, str) and ref.isdigit()):
            continue
        rdir = RUNNERS / ("abutron-v9-production-fp-" + ref[-4:])
        try:
            st = json.loads((rdir / "status.json").read_text())
            if str(st.get("account_suffix")) != ref[-4:]:
                continue
            doc = summarise(rdir, cid, now)
        except (OSError, ValueError, KeyError, TypeError):
            continue
        fd, tmp = tempfile.mkstemp(dir=OUT, prefix=".tmp-")
        with os.fdopen(fd, "w") as fh:
            json.dump(doc, fh, separators=(",", ":"))
        os.chown(tmp, pw.pw_uid, pw.pw_gid)
        os.chmod(tmp, 0o640)
        os.replace(tmp, OUT / (cid + ".json"))
        wrote.add(cid + ".json")
    for f in OUT.glob("*.json"):
        if f.name not in wrote:
            f.unlink(missing_ok=True)
    print("account-health exported:", len(wrote))


if __name__ == "__main__":
    sys.exit(main())
