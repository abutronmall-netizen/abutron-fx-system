#!/usr/bin/env python3
"""Strict broker D1-open fallback for non-D1 prospective Kronos research.

ONLY when all 65 actual M1/M5/M15/H1/H4 account OHLC sets are VERIFIED
and the 13 D1 records are explicitly unverified because the daily bar is
still open or outside the strict closure window. Never fabricates D1,
re-labels records, touches API tokens, or sends orders.
"""
from __future__ import annotations
import argparse,json,re,sys
from pathlib import Path
from datetime import datetime,timezone

APPROVED_ROOT=Path("/var/lib/abutron-deriv-kronos-shadow")
SYMBOLS=frozenset((
"R_10","R_25","R_50","R_75","R_100",
"CRASH150N","CRASH300N","CRASH600","CRASH1000",
"BOOM150N","BOOM300N","BOOM600","BOOM1000"))
TIMEFRAMES=("M1","M5","M15","H1","H4","D1")
OPEN_D1="UNVERIFIED_BAR_NOT_CLOSED_OR_OUTSIDE_WINDOW"

def validate(doc,*,now:datetime)->dict:
    if not isinstance(doc,dict) or any(doc.get(k)!=v for k,v in (
       ("provider","DERIV_CTRADER_DEMO"),
       ("permission","SCOPE_VIEW"),
       ("purpose","RESEARCH_SHADOW_NO_BROKER_ORDERS"),
       ("original_broker_data_only",True),
       ("expected_symbols",13),
       ("execution_authorized",False))):
       raise ValueError("AUTHENTICATED_VIEW_ONLY_MANIFEST_REQUIRED")
    if doc.get("timeframes")!=list(TIMEFRAMES):
       raise ValueError("SIX_TF_REGISTRY_REQUIRED")
    rows=doc.get("records")
    if not isinstance(rows,list) or len(rows)!=78:raise ValueError("EXACT_78_REGISTRY_RECORDS_REQUIRED")
    expected={(tf,s) for tf in TIMEFRAMES for s in SYMBOLS}
    indexed={}
    for r in rows:
        if not isinstance(r,dict):raise ValueError("MALFORMED_RECORD")
        key=(r.get("timeframe"),r.get("symbol"))
        if key not in expected or key in indexed:
            raise ValueError("UNEXPECTED_OR_DUPLICATE_TF_SYMBOL")
        indexed[key]=r
    if set(indexed)!=expected:raise ValueError("INCOMPLETE_TF_SYMBOL_REGISTRY")
    for (tf,s),r in indexed.items():
        required="BROKER_ROWS_VERIFIED" if tf!="D1" else OPEN_D1
        if r.get("status")!=required:raise ValueError(f"REJECTED_{tf}_STATUS")
        if tf!="D1":
            # No fake provenance, stale record or non-broker CSV replacements.
            if (r.get("source")!="AUTHENTICATED_DERIV_CTRADER_DEMO_ACCOUNT" or
                r.get("no_synthetic_bars") is not True or
                r.get("received_bars",0)<128 or
                not isinstance(r.get("sha256"),str) or len(r["sha256"])!=64):
                raise ValueError(f"UNVERIFIED_{tf}_BROKER_RECORD")
    try:
        asof=datetime.fromisoformat(doc["asof_utc"])
    except (ValueError,TypeError,KeyError):raise ValueError("BAD_ASOF") from None
    if asof.tzinfo is None or now.tzinfo is None:
        raise ValueError("UTC_TIMEZONE_REQUIRED")
    delta=(now-asof).total_seconds()
    if not (0<=delta<=180):raise ValueError("STALE_OR_FUTURE_SNAPSHOT")
    return {"verified_non_daily":65,
      "rejected_open_d1":13,
      "d1_synthetic_fallback_used":False,
      "eligible_model_timeframes":["M5","M15","H1"],
      "broker_orders_authorized":False}

def check(path:Path,*,now:datetime)->dict:
    if path.is_symlink() or not path.is_dir() or path.parent.resolve()!=APPROVED_ROOT.resolve() or (
       not re.fullmatch(r"snapshot_20\d{6}T\d{6}Z",path.name)):
       raise ValueError("SNAPSHOT_PATH_NOT_APPROVED")
    f=path/"manifest.json"
    if not f.is_file() or f.is_symlink():raise ValueError("MANIFEST_MISSING_OR_SYMLINK")
    return validate(json.loads(f.read_text()),now=now)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("snapshot",type=Path)
    args=parser.parse_args()
    try:
        r=check(args.snapshot,now=datetime.now(timezone.utc))
        print("AUTHENTICATED_NON_D1_BROKER_SETS=65/65")
        print("DAILY_OPEN_UNVERIFIED=13/13 (D1 DATA NEVER_FABRICATED)")
        print("M5_M15_H1_CAUSAL_RESEARCH_ONLY")
    except Exception as e:
        print("NON_D1_FALLBACK_FAIL_CLOSED="+type(e).__name__+":"+str(e)[:120])
        sys.exit(2)
