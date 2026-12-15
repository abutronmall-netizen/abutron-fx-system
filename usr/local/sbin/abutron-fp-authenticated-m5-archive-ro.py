#!/usr/bin/env python3
"""Append-only closed M5 archive from authenticated FP DEMO V305 exports.
No MT5 connection, order execution, CRM mutation, or model promotion.
"""
from __future__ import annotations
import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
import time

FEED = Path("/var/lib/abutron-fpmarkets-feed/partial")
ROOT = Path("/var/lib/abutron-fp-native-m5-archive")
DB = ROOT / "broker-closed-m5.sqlite3"
ACCOUNTS = {
    "0512": "35b81a287b6a030f2f46ff426b135e6c",
    "1636": "80cf848587fcec6311dd93560c1c46c6",
    "1622": "14eef404262094655b2040c8ced86a53",
    "2582": "6c396441ac5d4b76b2f1ffaf2951beb3",
}

def require(ok, code):
    if not ok:
        raise ValueError(code)

def authenticated_source(account, cid, now):
    path = FEED / (cid + ".json")
    fd = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        st = os.fstat(fd)
        require(stat.S_ISREG(st.st_mode) and st.st_uid == 0
                and st.st_nlink == 1 and stat.S_IMODE(st.st_mode) == 0o600
                and 100 <= st.st_size <= 3_000_000
                and -10 <= now - st.st_mtime < 170, "NATIVE_SOURCE_FILE_UNTRUSTED")
        body = os.read(fd, st.st_size + 1)
        end = os.fstat(fd)
        require(len(body) == st.st_size
                and (st.st_ino, st.st_mtime_ns, st.st_size)
                    == (end.st_ino, end.st_mtime_ns, end.st_size),
                "NATIVE_SOURCE_CHANGED_DURING_READ")
    finally:
        os.close(fd)
    doc = json.loads(body)
    checked = dt.datetime.fromisoformat(doc["checked_at_utc"].replace("Z","+00:00"))
    require(checked.tzinfo is not None
            and -10 <= now - checked.timestamp() < 170,
            "NATIVE_SNAPSHOT_NOT_CURRENT")
    require(doc.get("schema") == "abutron.fpmarkets.native.partial.readonly.v1"
            and doc.get("connection_id") == cid
            and doc.get("account_mode") == "DEMO"
            and doc.get("broker_server") == "FPMarketsSC-Demo"
            and doc.get("execution_enabled") is False
            and doc.get("orders_submitted") == 0
            and doc.get("parallel_forex_status") == "SIX_FOREX_R_VERIFIED_V305",
            "BROKER_ACCOUNT_OR_MODE_NOT_ATTESTED")
    mapping, bars = doc["mapping"], doc["bars"]
    # Broker catalogue is the symbol universe, not a hard entry veto:
    # GER40 may have no fresh broker bars while other symbols are valid.
    # Archive only native symbols with actual bars; retain individual
    # integrity/account validation below and never manufacture GER40.
    require(isinstance(mapping, dict) and isinstance(bars, dict)
            and bool(bars) and len(bars) <= len(mapping)
            and set(bars).issubset(set(mapping)),
            "BROKER_CATALOGUE_INVALID")
    out = []
    for canonical, group in bars.items():
        meta = mapping[canonical]
        actual = meta["actual"]
        require(meta.get("status") == "MAPPED" and meta.get("trade_mode") == 4
                and re.fullmatch(r"[A-Za-z0-9_.-]{2,32}", actual) is not None,
                "BROKER_SYMBOL_MAPPING_UNVERIFIED")
        rows = group.get("M5")
        require(isinstance(rows, list) and len(rows) >= 60,
                "BROKER_M5_WINDOW_INCOMPLETE")
        previous = 0
        for bar in rows:
            t = bar["time"]
            require(type(t) is int and t > previous and t % 300 == 0,
                    "BROKER_M5_BAR_TIME_INVALID")
            previous = t
            if t + 300 > now:  # never store current/unclosed bar
                continue
            vals = tuple(bar[x] for x in ("open", "high", "low", "close"))
            require(all(type(v) in (int, float) and math.isfinite(v) and v > 0 for v in vals)
                    and vals[2] <= min(vals[0], vals[3])
                    <= max(vals[0], vals[3]) <= vals[1],
                    "BROKER_M5_PRICE_INVALID")
            raw = bar["broker_time_raw"]
            require(type(raw) is int and raw - t == 7200,
                    "BROKER_TIME_OFFSET_MISMATCH")
            out.append((account, canonical, actual, t, *vals, raw))
    return hashlib.sha256(body).hexdigest(), out

def run():
    now = time.time()
    sources = [(account, *authenticated_source(account,cid,now))
               for account,cid in ACCOUNTS.items()]
    ROOT.mkdir(mode=0o700,parents=True,exist_ok=True)
    require(ROOT.stat().st_uid == 0 and stat.S_IMODE(ROOT.stat().st_mode)==0o700,
            "ARCHIVE_DIRECTORY_NOT_ROOT_PRIVATE")
    with sqlite3.connect(DB,timeout=8) as con:
        con.execute("PRAGMA journal_mode=DELETE")
        con.execute("CREATE TABLE IF NOT EXISTS closed_m5 ("
                    "account TEXT NOT NULL, symbol TEXT NOT NULL, broker_symbol TEXT NOT NULL,"
                    "start_time_utc INTEGER NOT NULL, open REAL NOT NULL, high REAL NOT NULL,"
                    "low REAL NOT NULL, close REAL NOT NULL, broker_time_raw INTEGER NOT NULL,"
                    "source_sha256 TEXT NOT NULL, first_seen_utc TEXT NOT NULL,"
                    "PRIMARY KEY(account,symbol,start_time_utc)) WITHOUT ROWID")
        con.execute("CREATE TABLE IF NOT EXISTS source_checks ("
                    "source_sha256 TEXT PRIMARY KEY, account TEXT NOT NULL,"
                    "observed_utc TEXT NOT NULL, input_rows INTEGER NOT NULL,"
                    "new_rows INTEGER NOT NULL)")
        con.execute("BEGIN IMMEDIATE")
        by_account = {}
        for account,digest,rows in sources:
            added = 0
            for row in rows:
                old=con.execute("SELECT broker_symbol,open,high,low,close,broker_time_raw "
                                "FROM closed_m5 WHERE account=? AND symbol=? AND start_time_utc=?",
                                (row[0],row[1],row[3])).fetchone()
                expected = (row[2], *row[4:8], row[8])
                require(old is None or old == expected,
                        "IMMUTABLE_BROKER_M5_BAR_CHANGED")
                if old is None:
                    con.execute("INSERT INTO closed_m5 VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                                (*row,digest,dt.datetime.now(dt.timezone.utc).isoformat()))
                    added+=1
            con.execute("INSERT OR IGNORE INTO source_checks VALUES (?,?,?,?,?)",
                        (digest,account,dt.datetime.now(dt.timezone.utc).isoformat(),
                         len(rows),added))
            by_account[account]={"input_bars":len(rows),"inserted":added}
        require(set(by_account) == set(ACCOUNTS),"ACCOUNT_SCOPE_INCOMPLETE")
        con.commit()
        os.chmod(DB,0o600)
        total=con.execute("SELECT COUNT(*) FROM closed_m5").fetchone()[0]
        print("FP_AUTHENTICATED_M5_ARCHIVE",json.dumps(
            {"accounts":by_account,"stored_total":total,
             "readonly_sources":True,"orders":0,"live_modified":False},
            sort_keys=True),flush=True)

if __name__ == "__main__":
    run()
