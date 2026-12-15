#!/usr/bin/env python3
"""One-shot owner-account Deriv cTrader DEMO executable quotes READ ONLY.
No execution, no persistence, no secrets, no live API; actively checks tick ages.
Uses previously confirmed SCOPE_VIEW root-only token and exact broker symbol names.
"""
from __future__ import annotations
import asyncio
import json
import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import websockets
import verify_deriv_ctrader_demo_readonly_v2_20261023 as base
import audit_deriv_ctrader_12_symbol_contracts_20261029 as contracts

DEMO_WS="wss://demo.ctraderapi.com:5036"
SUBSCRIBE=2127
SUBSCRIBED=2128
SPOT_EVENT=2131
UNSUBSCRIBE=2129
UNSUBSCRIBED=2130
BROKER_ERRORS=frozenset({2142,50})
READONLY_MESSAGES=frozenset({SUBSCRIBE,UNSUBSCRIBE,2100,2102,2114})
MAX_WALL_TIME=24
MAX_FRESH_SECONDS=10

def positive_price(raw):
    if type(raw) not in (int,str):
        return None
    try:
        value=Decimal(str(raw))
    except InvalidOperation:
        return None
    if not value.is_finite() or value<=0 or value>Decimal("100000000000000000"):
        return None
    return value/Decimal("100000")

def parse_spot(payload,account_id,registered_symbols,now=None):
    if not isinstance(payload,dict) or str(payload.get("ctidTraderAccountId"))!=str(account_id):
        raise base.Blocked("SPOT_EVENT_WRONG_ACCOUNT")
    sid=payload.get("symbolId")
    if type(sid) is bool or not str(sid).isdecimal() or int(sid) not in registered_symbols:
        raise base.Blocked("SPOT_EVENT_UNREGISTERED_SYMBOL")
    bid=positive_price(payload.get("bid"))
    ask=positive_price(payload.get("ask"))
    now=time.time() if now is None else now
    raw_ts=payload.get("timestamp")
    try:
        timestamp=int(raw_ts) if type(raw_ts) in (int,str) and str(raw_ts).isdecimal() else None
    except ValueError:
        timestamp=None
    age=None if timestamp is None else now-timestamp/1000
    fresh=age is not None and -3 <= age <= MAX_FRESH_SECONDS
    spread_ok=bid is not None and ask is not None and ask>=bid
    return {
        "symbol_id":int(sid),
        "status":"FRESH_SPREAD_VERIFIED" if fresh and spread_ok else "INCOMPLETE_OR_STALE",
        "bid":str(bid) if bid is not None else "MISSING",
        "ask":str(ask) if ask is not None else "MISSING",
        "spread":str(ask-bid) if spread_ok else "UNKNOWN",
        "quote_age_sec":str(round(max(0,age),2)) if age is not None else "UNVERIFIED",
    }

def _wire(code,aid,ids):
    if code not in READONLY_MESSAGES:
        raise base.Blocked("DISALLOWED_WIRE_CODE")
    if code not in (SUBSCRIBE,UNSUBSCRIBE):
        raise base.Blocked("ONLY_READONLY_SPOT_SUBSCRIPTIONS")
    return json.dumps({"payloadType":code,
       "clientMsgId":"abutron-readonly-spot-"+str(code),
       "payload":{"ctidTraderAccountId":aid, "symbolId":ids,
                  **({"subscribeToSpotTimestamp":True} if code==SUBSCRIBE else {})}},
       separators=(",",":"))

async def gather_spots(ws,aid,ids):
    if not ids or len(ids)>12 or len(set(ids))!=len(ids):
        raise base.Blocked("INVALID_SUBSCRIPTION_INSTRUMENT_SET")
    await ws.send(_wire(SUBSCRIBE,aid,ids))
    ack=False
    results={}
    deadline=time.monotonic()+MAX_WALL_TIME
    while time.monotonic()<deadline:
        try:
            msg=await asyncio.wait_for(ws.recv(),timeout=min(3,max(.1,deadline-time.monotonic())))
        except asyncio.TimeoutError:
            continue
        try:
            obj=json.loads(msg)
        except (ValueError,TypeError):
            raise base.Blocked("BROKER_NON_JSON_EVENT") from None
        if not isinstance(obj,dict):
            raise base.Blocked("BROKER_EVENT_NOT_OBJECT")
        kind=obj.get("payloadType")
        if kind in BROKER_ERRORS:
            raise base.Blocked("BROKER_REFUSED_SPOT_SUBSCRIPTION")
        data=obj.get("payload")
        if kind==SUBSCRIBED:
            if not isinstance(data,dict) or str(data.get("ctidTraderAccountId"))!=str(aid):
                raise base.Blocked("BROKER_ACK_ACCOUNT_MISMATCH")
            ack=True
        if kind==SPOT_EVENT:
            event=parse_spot(data,aid,set(ids))
            sid=event["symbol_id"]
            if event["status"]=="FRESH_SPREAD_VERIFIED" or sid not in results:
                results[sid]=event
        if ack and len(results)==len(ids) and all(x["status"]=="FRESH_SPREAD_VERIFIED" for x in results.values()):
            break
    try:
        await ws.send(_wire(UNSUBSCRIBE,aid,ids))
    except Exception:
        pass
    if not ack:
        raise base.Blocked("BROKER_SPOT_SUBSCRIPTION_ACK_MISSING")
    return results

async def probe():
    app,view,aid=base.preflight()
    async with websockets.connect(DEMO_WS,open_timeout=7,close_timeout=3,
                                  max_size=<num>,ping_interval=None) as ws:
        await base.request(ws,2100,{"clientId":app["client_id"],"clientSecret":app["client_secret"]})
        await base.request(ws,2102,{"ctidTraderAccountId":aid,"accessToken":view["access_token"]},aid)
        inv=await base.request(ws,2114,{"ctidTraderAccountId":aid},aid)
        ids_by_canon=contracts.find_exact_matches(inv.get("symbol",[]))
        ids=[x for x in ids_by_canon.values() if x is not None]
        if len(ids)!=12:
            raise base.Blocked("BROKER_12_SYMBOL_EXACT_MAPPING_CHANGED")
        results=await gather_spots(ws,aid,ids)
    print("DERIV_DEMO_EXECUTABLE_SPOT_READONLY_AUDIT_COMPLETE")
    print("MATCHED_CTRADER_SYMBOLS=12/12")
    good=0
    for canon,sid in ids_by_canon.items():
        q=results.get(sid)
        if q is None:
            print("TARGET="+canon+" QUOTE_STATUS=NO_EVENT")
        else:
            if q["status"]=="FRESH_SPREAD_VERIFIED": good+=1
            print("TARGET="+canon+" QUOTE_STATUS="+q["status"]+
                  " bid="+q["bid"]+" ask="+q["ask"]+" spread="+q["spread"]+
                  " tick_age_sec="+q["quote_age_sec"])
    print("CURRENT_FRESH_BID_ASK="+str(good)+"/12")
    print("ONE_SHOT_DEMO_FEED_CHECK_NOT_SOAK_CERTIFICATION")
    print("NO_BROKER_ORDERS; NO_LIVE; HARD_USD10_CAP_NOT_YET_VERIFIED")
    return 0

def main():
    try:
        return asyncio.run(probe())
    except base.Blocked as exc:
        print("DERIV_SPOT_READONLY_BLOCKED_"+str(exc))
    except Exception:
        print("DERIV_SPOT_READONLY_NETWORK_OR_UNEXPECTED_RESPONSE")
    return 2

if __name__=="__main__":
    raise SystemExit(main())
