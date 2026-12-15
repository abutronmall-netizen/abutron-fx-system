#!/usr/bin/env python3
"""Deriv cTrader DEMO view-only historical snapshot M1 through D1, 13 symbols.
Scheduled ROOT collector, no new/amend/close orders; unchanged root0600 credentials.
Works only through official demo websocket payloadTypes 2100,2102,2114,2137.
Immutable timestamped snapshot. Rejects mismatched account/period or bars.
"""
from __future__ import annotations
import asyncio
import csv
import hashlib
import json
import os
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import sys
import time
import websockets
import verify_deriv_ctrader_demo_readonly_v2_20261023 as base
import audit_deriv_ctrader_13_symbol_contracts_20261023 as universe

HOST="wss://demo.ctraderapi.com:5036"
# Official Spotware period enum: 1, 5, 7, 9, 10, 12.
TIMEFRAMES={
    "M1":(1,60,3),
    "M5":(5,300,8),
    "M15":(7,900,26),
    "H1":(9,3600,120),
    "H4":(10,14400,500),
    "D1":(12,86400,1600),
}
LIMIT=768
DATA_ROOT=Path("/var/lib/abutron-deriv-kronos-shadow")
ALLOWED_TYPES=frozenset({2100,2102,2114,2137})
COLUMNS=("timestamps","open","high","low","close","tick_volume")

def uint(value,label,maxval=10**16):
    if type(value) not in (str,int) or not str(value).isdecimal():
        raise base.Blocked("INVALID_"+label)
    n=int(value)
    if n<0 or n>maxval:
        raise base.Blocked("OUT_OF_RANGE_"+label)
    return n

def parse_bar(raw,earliest,cutoff,seconds):
    if not isinstance(raw,dict):
        raise base.Blocked("INVALID_BAR_OBJECT")
    stamp=uint(raw.get("utcTimestampInMinutes"),"BAR_TIMESTAMP")*60
    if stamp<earliest or stamp+seconds>cutoff:
        raise base.Blocked("BAR_NOT_CLOSED_OR_OUTSIDE_WINDOW")
    # cTrader stores timestamps at the opening tick, not guaranteed to align to period start
    # for instruments without a tick at period boundary. Preserve original times.
    low=uint(raw.get("low"),"LOW",10**15)
    op=low+uint(raw.get("deltaOpen",0),"DELTA_OPEN",10**15)
    hi=low+uint(raw.get("deltaHigh",0),"DELTA_HIGH",10**15)
    close=low+uint(raw.get("deltaClose",0),"DELTA_CLOSE",10**15)
    if low<=0 or not low<=min(op,close)<=max(op,close)<=hi:
        raise base.Blocked("OHLC_OUT_OF_RANGE")
    vol=uint(raw.get("volume"),"BROKER_TICK_COUNT",10**12)
    return {"epoch":stamp,"timestamps":datetime.fromtimestamp(stamp,timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "open":str(Decimal(op)/100000),"high":str(Decimal(hi)/100000),
            "low":str(Decimal(low)/100000),"close":str(Decimal(close)/100000),
            "tick_volume":vol}

def parse_reply(raw,account,symbol,period,seconds,earliest,cutoff):
    if not isinstance(raw,str) or len(raw)>4_000_000:
        raise base.Blocked("HISTORY_FRAME_SIZE_INVALID")
    try:frame=json.loads(raw)
    except (ValueError,TypeError):
        raise base.Blocked("HISTORY_FRAME_NOT_JSON") from None
    if not isinstance(frame,dict) or frame.get("payloadType")!=2138:
        raise base.Blocked("HISTORY_ERROR_OR_WRONG_MESSAGE")
    payload=frame.get("payload")
    if not isinstance(payload,dict) or str(payload.get("ctidTraderAccountId"))!=str(account):
        raise base.Blocked("BROKER_ACCOUNT_ID_MISMATCH")
    if str(payload.get("period"))!=str(period):
        raise base.Blocked("BROKER_PERIOD_MISMATCH")
    if payload.get("symbolId") is not None and str(payload.get("symbolId"))!=str(symbol):
        raise base.Blocked("BROKER_SYMBOL_ID_MISMATCH")
    data=payload.get("trendbar",[])
    if not isinstance(data,list) or len(data)>LIMIT:
        raise base.Blocked("TREND_BAR_COUNT_INVALID")
    # H4 broker time bars can be anchored to the broker session rather than
    # UTC midnight multiples of four hours. Never synthesize or shift timestamps.
    # Only exclude the final *unclosed* H4 bar; never silently exclude malformed
    # accounts, periods, symbols, candles, or out-of-range ancient/future rows.
    clean=[]
    excluded_h4_unclosed=0
    for item in data:
        if not isinstance(item,dict):
            raise base.Blocked("INVALID_BAR_OBJECT")
        stamp=uint(item.get("utcTimestampInMinutes"),"BAR_TIMESTAMP")*60
        if (seconds==14400 and earliest<=stamp<cutoff and
            stamp+seconds>cutoff and stamp+seconds<=cutoff+seconds):
            excluded_h4_unclosed+=1
            if excluded_h4_unclosed>1:
                raise base.Blocked("MULTIPLE_UNCLOSED_H4_BARS")
            continue
        clean.append(parse_bar(item,earliest,cutoff,seconds))
    rows=sorted(clean,key=lambda x:x["epoch"])
    if len(set(x["epoch"] for x in rows))!=len(rows):
        raise base.Blocked("TREND_BAR_DUPLICATES")
    # Some times may not align to the timeframe boundary (first tick late);
    # those irregularities cannot support a contiguous inference window.
    # Store originals, declare no valid continuous interval for those spans.
    aligned=lambda e: e%seconds==0
    gaps=sum(1 for a,b in zip(rows,rows[1:]) if b["epoch"]-a["epoch"]!=seconds)
    longest=cur=0
    for i,row in enumerate(rows):
        cur=(cur+1 if aligned(row["epoch"]) and
             (i==0 or (rows[i-1]["epoch"]%seconds==0 and
             row["epoch"]-rows[i-1]["epoch"]==seconds)) else
             (1 if aligned(row["epoch"]) else 0))
        longest=max(longest,cur)
    return rows,{"received_bars":len(rows),"excluded_unclosed_h4_bars":excluded_h4_unclosed,"non_contiguous_transitions":gaps,
                 "longest_aligned_contiguous_run":longest,
                 "has_more":bool(payload.get("hasMore",False)),
                 "source":"AUTHENTICATED_DERIV_CTRADER_DEMO_ACCOUNT",
                 "volume_semantics":"BROKER_TICK_COUNT_NOT_TRADING_VOLUME",
                 "no_synthetic_bars":True}

async def snapshot():
    if os.geteuid()!=0:
        raise base.Blocked("OWNER_ROOT_REQUIRED")
    app,view,account=base.preflight()
    now=int(time.time())
    label=datetime.fromtimestamp(now,timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest=DATA_ROOT/("snapshot_"+label)
    if dest.exists() or dest.is_symlink():
        raise base.Blocked("IMMUTABLE_SNAPSHOT_COLLISION")
    DATA_ROOT.mkdir(mode=0o755,parents=True,exist_ok=True)
    # The next, unprivileged evaluation phase may read market-only files.
    os.chmod(DATA_ROOT,0o755)
    entries=[]
    # Only one broker account authenticated and one outstanding request at a time.
    async with websockets.connect(HOST,open_timeout=8,close_timeout=4,max_size=4_000_000,ping_interval=None) as ws:
        await base.request(ws,2100,{"clientId":app["client_id"],"clientSecret":app["client_secret"]})
        await base.request(ws,2102,{"ctidTraderAccountId":account,"accessToken":view["access_token"]},account)
        listing=await base.request(ws,2114,{"ctidTraderAccountId":account},account)
        approved=universe.find_exact_matches(listing.get("symbol",[]))
        if len(approved)!=13 or any(x is None for x in approved.values()):
            raise base.Blocked("APPROVED_13_SYMBOL_REGISTRY_MISMATCH")
        dest.mkdir(mode=0o755)
        os.chmod(dest,0o755)  # root-owned, immutable market-data snapshot
        for name,(period,seconds,days) in TIMEFRAMES.items():
            cutoff=now//seconds*seconds
            earliest=cutoff-days*86400
            for canonical,sid in approved.items():
                await asyncio.sleep(0.30)
                query={"payloadType":2137,"clientMsgId":"abutron-research-"+name+"-"+canonical,
                       "payload":{"ctidTraderAccountId":account,"symbolId":sid,
                                  "period":period,"fromTimestamp":earliest*1000,
                                  "toTimestamp":cutoff*1000-1,"count":LIMIT}}
                await ws.send(json.dumps(query,separators=(",",":")))
                item={"symbol":canonical,"timeframe":name,"period":period,
                      "seconds_per_bar":seconds,"requested_max":LIMIT}
                try:
                    raw=await asyncio.wait_for(ws.recv(),timeout=12)
                    rows,info=parse_reply(raw,account,sid,period,seconds,earliest,cutoff)
                    if len(rows)<128:
                        item.update({"status":"INSUFFICIENT_BROKER_BARS",**info})
                    else:
                        filepath=dest/(name+"_"+canonical+".csv")
                        with filepath.open("x",newline="",encoding="utf8") as f:
                            writer=csv.DictWriter(f,fieldnames=COLUMNS)
                            writer.writeheader()
                            for r in rows:writer.writerow({k:r[k] for k in COLUMNS})
                            f.flush();os.fsync(f.fileno())
                        os.chmod(filepath,0o644)
                        item.update({"status":"BROKER_ROWS_VERIFIED",**info,
                                     "sha256":hashlib.sha256(filepath.read_bytes()).hexdigest(),
                                     "first_utc":rows[0]["timestamps"],
                                     "last_utc":rows[-1]["timestamps"]})
                except base.Blocked as err:
                    # Never continue after a cross-account or cross-instrument response.
                    if any(x in str(err) for x in ("ACCOUNT_ID_MISMATCH","SYMBOL_ID_MISMATCH")):
                        raise
                    item["status"]="UNVERIFIED_"+str(err)
                except asyncio.TimeoutError:
                    item["status"]="BROKER_TIMEOUT"
                entries.append(item)
                print("TF="+name+" SYMBOL="+canonical+
                      " STATUS="+item["status"]+
                      " ROWS="+str(item.get("received_bars",0))+
                      " MAX_RUN="+str(item.get("longest_aligned_contiguous_run",0)),
                      flush=True)
    manifest={"schema":1,"provider":"DERIV_CTRADER_DEMO","permission":"SCOPE_VIEW",
              "purpose":"RESEARCH_SHADOW_NO_BROKER_ORDERS",
              "asof_utc":datetime.fromtimestamp(now,timezone.utc).isoformat(),
              "expected_symbols":13,"timeframes":list(TIMEFRAMES),
              "original_broker_data_only":True,"execution_authorized":False,
              "records":entries}
    f=dest/"manifest.json"
    with f.open("x",encoding="utf8") as w:
        json.dump(manifest,w,sort_keys=True,indent=2);w.write("\n")
    os.chmod(f,0o644)
    good=sum(r["status"]=="BROKER_ROWS_VERIFIED" for r in entries)
    print("DERIV_13_SIX_TF_DEMO_HISTORY_SNAPSHOT_FINISHED")
    print("DATASET_DIRECTORY="+str(dest))
    print("AUTHENTICATED_TF_SYMBOL_SETS="+str(good)+"/78")
    print("HISTORICAL_RESEARCH_ONLY; NO_TRADES; LIVE_DISABLED")
    return 0

if __name__=="__main__":
    try:raise SystemExit(asyncio.run(snapshot()))
    except base.Blocked as err:
        print("DERIV_13_ALLTF_SNAPSHOT_BLOCKED_"+str(err));raise SystemExit(2)
    except Exception:
        print("DERIV_13_ALLTF_SNAPSHOT_NETWORK_OR_POLICY_FAIL");raise SystemExit(2)
