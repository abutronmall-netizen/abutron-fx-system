#!/usr/bin/env python3
"""Read-only DERIV cTrader DEMO symbol specifications; never sends orders.
Requires previously confirmed root-only approved-app + SCOPE_VIEW DEMO token.
Uses exact account catalogue names; no prefix matching or guessed symbol IDs.
All values printed originate from authenticated broker responses.
"""
from __future__ import annotations
import asyncio
import json
from decimal import Decimal, InvalidOperation
import websockets
import verify_deriv_ctrader_demo_readonly_v2_20261023 as base

WSS = "wss://demo.ctraderapi.com:5036"
SYMBOL_BY_ID_REQ = 2116
SYMBOL_BY_ID_RES = 2117
AUDIT_TARGETS = {
    "R_10": ("VOLATILITY 10 INDEX", "R_10"),
    "R_25": ("VOLATILITY 25 INDEX", "R_25"),
    "R_50": ("VOLATILITY 50 INDEX", "R_50"),
    "R_75": ("VOLATILITY 75 INDEX", "R_75"),
    "R_100": ("VOLATILITY 100 INDEX", "R_100"),
    "CRASH150N": ("CRASH 150 INDEX", "CRASH150N"),
    "CRASH300N": ("CRASH 300 INDEX", "CRASH300N"),
    "CRASH600": ("CRASH 600 INDEX", "CRASH600"),
    "CRASH1000": ("CRASH 1000 INDEX", "CRASH1000"),
    "BOOM150N": ("BOOM 150 INDEX", "BOOM150N"),
    "BOOM300N": ("BOOM 300 INDEX", "BOOM300N"),
    "BOOM600": ("BOOM 600 INDEX", "BOOM600"),
    "BOOM1000": ("BOOM 1000 INDEX", "BOOM1000"),
}

def _symbol_id(item):
    if not isinstance(item,dict):
        raise base.Blocked("BROKER_SYMBOL_ITEM_NOT_OBJECT")
    i=item.get("symbolId")
    if type(i) is int and i>0:
        return i
    if type(i) is str and i.isdecimal() and int(i)>0:
        return int(i)
    raise base.Blocked("BROKER_SYMBOL_ID_INVALID")

def find_exact_matches(catalog):
    if not isinstance(catalog,list) or len(catalog)>2000:
        raise base.Blocked("BROKER_CATALOG_SHAPE_INVALID")
    matches={}
    for canon, aliases in AUDIT_TARGETS.items():
        found=[]
        for item in catalog:
            if not isinstance(item,dict):
                raise base.Blocked("BROKER_CATALOG_ITEM_INVALID")
            name=item.get("symbolName")
            if not isinstance(name,str):
                name=item.get("name")
            if isinstance(name,str) and name.strip().upper() in aliases:
                found.append(_symbol_id(item))
        if len(found)>1:
            raise base.Blocked("BROKER_SYMBOL_AMBIGUITY_"+canon)
        matches[canon]=found[0] if len(found)==1 else None
    present=[x for x in matches.values() if x is not None]
    if len(present)!=len(set(present)):
        raise base.Blocked("ONE_BROKER_ID_MATCHES_MULTIPLE_TARGETS")
    return matches

def _safe_protocol_number(value):
    if isinstance(value,bool):
        return "NOT_RETURNED"
    if type(value) not in (int,str):
        return "NOT_RETURNED"
    try:
        d=Decimal(str(value))
    except InvalidOperation:
        return "NOT_RETURNED"
    if not d.is_finite() or d<0 or d>Decimal("100000000000000000000000"):
        return "NOT_RETURNED"
    return str(d)

def cents_to_units(value):
    x=_safe_protocol_number(value)
    if x=="NOT_RETURNED":
        return x
    return str((Decimal(x)/Decimal("100")).normalize())

def inspect_full_spec(spec):
    if not isinstance(spec,dict):
        raise base.Blocked("BROKER_FULL_SYMBOL_NOT_OBJECT")
    symbol_id=_symbol_id(spec)
    return {
        "symbol_id":symbol_id,
        "min_units":cents_to_units(spec.get("minVolume")),
        "volume_step_units":cents_to_units(spec.get("stepVolume")),
        "max_units":cents_to_units(spec.get("maxVolume")),
        "lot_size_units":cents_to_units(spec.get("lotSize")),
        "digits":_safe_protocol_number(spec.get("digits")),
        "pip_position":_safe_protocol_number(spec.get("pipPosition")),
        "sl_distance":_safe_protocol_number(spec.get("slDistance")),
        "gsl_supported":("YES" if spec.get("guaranteedStopLoss") is True else
                         "NO" if spec.get("guaranteedStopLoss") is False else "NOT_RETURNED"),
        "trading_mode":str(spec.get("tradingMode","NOT_RETURNED"))[:42]
        if str(spec.get("tradingMode","NOT_RETURNED")).replace("_","").isalnum() else "NOT_RETURNED",
    }

async def full_specs(ws, aid, ids):
    frame={"payloadType":SYMBOL_BY_ID_REQ,
           "clientMsgId":"abutron-readonly-full-symbol-specs",
           "payload":{"ctidTraderAccountId":aid,"symbolId":ids}}
    await ws.send(json.dumps(frame,separators=(",",":")))
    try:
        raw=await asyncio.wait_for(ws.recv(),timeout=12)
    except asyncio.TimeoutError:
        raise base.Blocked("SYMBOL_DETAIL_TIMEOUT") from None
    try:
        msg=json.loads(raw)
    except (ValueError,TypeError):
        raise base.Blocked("SYMBOL_DETAIL_BAD_JSON") from None
    if not isinstance(msg,dict):
        raise base.Blocked("SYMBOL_DETAIL_NOT_OBJECT")
    if msg.get("payloadType") in (2142,50):
        raise base.Blocked("SYMBOL_DETAIL_BROKER_REJECTED")
    if msg.get("payloadType")!=SYMBOL_BY_ID_RES:
        raise base.Blocked("SYMBOL_DETAIL_WRONG_RESPONSE_TYPE")
    payload=msg.get("payload")
    if not isinstance(payload,dict) or str(payload.get("ctidTraderAccountId"))!=str(aid):
        raise base.Blocked("SYMBOL_DETAIL_ACCOUNT_ID_MISMATCH")
    specs=payload.get("symbol",[])
    if not isinstance(specs,list) or len(specs)>len(ids):
        raise base.Blocked("SYMBOL_DETAIL_RETURN_SHAPE_INVALID")
    out={}
    for spec in specs:
        checked=inspect_full_spec(spec)
        sid=checked["symbol_id"]
        if sid not in ids or sid in out:
            raise base.Blocked("SYMBOL_DETAIL_UNEXPECTED_OR_DUPLICATE_ID")
        out[sid]=checked
    return out

async def audit():
    app,view,aid=base.preflight()
    async with websockets.connect(WSS,open_timeout=7,close_timeout=3,
                                  max_size=<num>,ping_interval=None) as ws:
        await base.request(ws,2100,{"clientId":app["client_id"],
                                    "clientSecret":app["client_secret"]})
        await base.request(ws,2102,{"ctidTraderAccountId":aid,
                                    "accessToken":view["access_token"]},aid)
        catalog_res=await base.request(ws,2114,{"ctidTraderAccountId":aid},aid)
        catalog=catalog_res.get("symbol",[])
        matches=find_exact_matches(catalog)
        ids=[sid for sid in matches.values() if sid is not None]
        specs=await full_specs(ws,aid,ids) if ids else {}
    print("DERIV_CTRADER_DEMO_13_SYMBOL_READONLY_AUDIT_COMPLETE")
    print("AVAILABLE_ACCOUNT_SYMBOLS="+str(len(catalog)))
    print("EXACT_MATCHES="+str(len(ids))+"/13")
    for canonical,sid in matches.items():
        if sid is None:
            print("TARGET="+canonical+" STATUS=MISSING_EXACT_MATCH")
            continue
        item=specs.get(sid)
        if item is None:
            print("TARGET="+canonical+" STATUS=FULL_SPEC_NOT_RETURNED")
            continue
        print("TARGET="+canonical+
              " STATUS=FULL_SPEC_RETURNED"+
              " min_units="+item["min_units"]+
              " step_units="+item["volume_step_units"]+
              " lot_units="+item["lot_size_units"]+
              " sl_distance_raw="+item["sl_distance"]+
              " gsl_available="+item["gsl_supported"]+
              " trading_mode="+item["trading_mode"])
    print("NO_BROKER_ORDERS_SENT; NO_LIVE_CONNECTION; READ_ONLY_SCOPE")
    print("RISK_USD_CAP_AND_QUOTE_SPREAD_STILL_REQUIRE_SEPARATE_CERTIFICATION")
    return 0

def main():
    try:
        return asyncio.run(audit())
    except base.Blocked as e:
        print("DERIV_SYMBOLS_AUDIT_BLOCKED_"+str(e))
    except Exception:
        # Never log exception details: they might contain credentials.
        print("DERIV_SYMBOLS_AUDIT_NETWORK_OR_UNEXPECTED_RESPONSE")
    return 2

if __name__=="__main__":
    raise SystemExit(main())
