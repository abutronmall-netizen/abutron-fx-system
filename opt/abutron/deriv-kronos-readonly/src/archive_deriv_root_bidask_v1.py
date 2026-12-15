#!/usr/bin/env python3
"""Root-only quote archiver for EXISTING approved Deriv DEMO SCOPE_VIEW probe.

No SDK, broker logins, credentials, placement requests or network operations.
Inputs must be audited stdout of a bounded view-only cTrader quote probe.
Output is root-owned 0644 file with prices, instantaneous spread and symbol.
Never infer commission, swap, slippage, executable fill or profitability.
"""
from __future__ import annotations
from pathlib import Path
import os,json,sys,time,hashlib,re,math
from decimal import Decimal,InvalidOperation

STATE=Path("/var/lib/abutron-deriv-kronos-shadow")
SYMBOLS=frozenset(("R_10","R_25","R_50","R_75","R_100","CRASH150N",
         "CRASH300N","CRASH600","CRASH1000","BOOM150N","BOOM300N","BOOM600","BOOM1000"))
QUOTE=re.compile(r'^TARGET=([A-Z0-9_]+) QUOTE_STATUS=FRESH_SPREAD_VERIFIED bid=([0-9.]+) ask=([0-9.]+) spread=([0-9.]+) tick_age_sec=([0-9.]+)$')
def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def parsed(log,snapshot):
    if os.geteuid()!=0:raise ValueError("ROOT_QUOTE_ARCHIVE_REQUIRED")
    log=Path(log);snapshot=Path(snapshot)
    if snapshot.resolve().parent!=STATE.resolve() or not snapshot.name.startswith("snapshot_") or not (snapshot/"manifest.json").is_file():
        raise ValueError("NOT_APPROVED_ROOT_BROKER_SNAPSHOT")
    # No token file must be passed to this parser. Limited stdout only.
    if log.is_symlink() or not log.is_file() or log.stat().st_size>15000:
        raise ValueError("UNTRUSTED_OR_OVERSIZED_QUOTE_STDOUT")
    lines=log.read_text(errors="strict").splitlines()
    if ("DERIV_DEMO_EXECUTABLE_SPOT_READONLY_AUDIT_COMPLETE" not in lines or
        "MATCHED_CTRADER_SYMBOLS=13/13" not in lines or
        "CURRENT_FRESH_BID_ASK=13/13" not in lines or
        "NO_BROKER_ORDERS; NO_LIVE; HARD_USD10_CAP_NOT_YET_VERIFIED" not in lines):
        raise ValueError("ROOT_READONLY_13_QUOTE_PROBE_NOT_PASSED")
    stamp=time.time()
    records=[]
    for text in lines:
        if not text.startswith("TARGET="):continue
        m=QUOTE.fullmatch(text)
        if m is None:raise ValueError("BAD_OR_STALE_BROKER_QUOTE_ROW")
        sym,bs,ast,spread_str,age_str=m.groups()
        vals=[Decimal(x) for x in (bs,ast,spread_str,age_str)]
        bid,ask,spread,age=vals
        if any(not v.is_finite() for v in vals) or not 0<bid<=ask or spread!=ask-bid or age<0 or age>10:
            raise ValueError("INCONSISTENT_REAL_SPREAD_OR_STALE_TICK")
        records.append({"symbol":sym,"bid":float(bid),"ask":float(ask),
            "broker_tick_age_seconds":float(age),
            "quote_timestamp_approx_epoch":round(stamp-float(age),3),
            "bidask_price_is_cTrader_DEMO_account_bound":True})
    if len(records)!=13 or {x["symbol"] for x in records}!=SYMBOLS:
        raise ValueError("MISSING_OR_DUPLICATE_13_REAL_QUOTE_ROWS")
    return {
        "schema":"ABUTRON_DERIV_SCOPE_VIEW_SPOT_13_V1",
        "snapshot":snapshot.name,
        "broker_snapshot_manifest_sha256":sha(snapshot/"manifest.json"),
        "archive_created_at_utc_epoch":stamp,
        "probe_readonly_output_sha256":sha(log),
        "permission":"SCOPE_VIEW","environment":"DEMO",
        "broker_orders_sent":0,"live_enabled":False,
        "instantaneous_spread_not_actual_execution_fill":True,
        "commission_swap_slippage_unverified":True,
        "quotes":records,
    }

def archive(log,snapshot):
    data=parsed(log,snapshot)
    dest=STATE/(data["snapshot"]+"_deriv_readonly_spot_quotes.json")
    if dest.exists() or dest.is_symlink():
        raise ValueError("NO_OVERWRITE_REAL_SPOT_QUOTES")
    bits=(json.dumps(data,sort_keys=True,indent=2,allow_nan=False)+"\n").encode()
    fd=os.open(dest,os.O_WRONLY|os.O_EXCL|os.O_CREAT,0o644)
    with os.fdopen(fd,"wb") as f:
        f.write(bits);f.flush();os.fsync(f.fileno())
    os.chmod(dest,0o644)
    print("ROOT_OWNED_DERIV_13_SPOT_ARCHIVE_PASS",flush=True)
    print("AUTHENTICATED_BID_ASK_SYMBOL_COUNT=13/13",flush=True)
    print("SOURCE_BROKER_SNAPSHOT="+data["snapshot"],flush=True)
    print("BROKER_ORDERS=0 REAL_COMMISSION_SLIPPAGE_UNKNOWN")

if __name__=="__main__":
    try:
        if len(sys.argv)!=3:raise ValueError("INPUT_LOG_AND_BROKER_SNAPSHOT_REQUIRED")
        archive(sys.argv[1],sys.argv[2])
    except Exception as e:
        print("ROOT_QUOTE_ARCHIVE_FAIL_CLOSED:"+type(e).__name__+":"+str(e)[:90],flush=True)
        raise SystemExit(2)
