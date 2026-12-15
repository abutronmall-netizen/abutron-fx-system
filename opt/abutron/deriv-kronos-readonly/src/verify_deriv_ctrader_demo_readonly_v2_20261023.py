#!/usr/bin/env python3
"""One-shot DEMO account read-only acceptance. No orders or credentials printed."""
from __future__ import annotations
import asyncio
import json
import os
import stat
from decimal import Decimal
from pathlib import Path
import websockets

VAULT=Path("/etc/abutron")
APP=VAULT/"deriv-ctrader-approved-app.json"
BOUND=VAULT/"deriv-ctrader-demo-view-token.json"
WSS="wss://demo.ctraderapi.com:5036"

# Allowlist only application auth, account auth, trader snapshot,
# open positions/pending-order reconciliation, instrument discovery.
ALLOWED=frozenset({2100,2102,2121,2124,2114})
EXPECT={2100:2101,2102:2103,2121:2122,2124:2125,2114:2115}

class Blocked(Exception):
    pass

def read_root_file(path):
    st=path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid!=0 or stat.S_IMODE(st.st_mode)!=0o600:
        raise Blocked("ROOT_0600_FILE_REQUIRED")
    if st.st_size>16384 or st.st_size<30:
        raise Blocked("VAULT_FILE_SIZE_INVALID")
    obj=json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(obj,dict):
        raise Blocked("VAULT_FORMAT_INVALID")
    return obj

def preflight():
    if os.geteuid()!=0:
        raise Blocked("ROOT_REQUIRED")
    st=VAULT.stat()
    if st.st_uid!=0 or stat.S_IMODE(st.st_mode)!=0o700:
        raise Blocked("VAULT_DIRECTORY_NOT_ROOT_0700")
    app=read_root_file(APP)
    view=read_root_file(BOUND)
    if any(app.get(k)!=v for k,v in {
        "provider":"SPOTWARE_CTRADER_OPEN_API","intended_broker":"DERIV",
        "intended_environment":"DEMO","required_authorization_scope":"accounts",
        "broker_order_enabled":False}.items()):
        raise Blocked("APP_POLICY_INVALID")
    if any(view.get(k)!=v for k,v in {
        "provider":"SPOTWARE_CTRADER_OPEN_API","broker":"DERIV",
        "environment":"DEMO","permission":"SCOPE_VIEW","scope":"accounts",
        "trading_enabled":False}.items()):
        raise Blocked("ACCOUNT_POLICY_INVALID")
    aid=view.get("ctid_trader_account_id")
    if isinstance(aid,bool) or not str(aid).isdecimal() or int(aid)<=0:
        raise Blocked("ACCOUNT_BINDING_ID_INVALID")
    for key in ("client_id","client_secret"):
        if not isinstance(app.get(key),str) or len(app[key])<8:
            raise Blocked("APPLICATION_IDENTITY_MISSING")
    if not isinstance(view.get("access_token"),str) or len(view["access_token"])<12:
        raise Blocked("BOUND_ACCESS_TOKEN_MISSING")
    return app,view,int(aid)

def message(code, fields):
    if code not in ALLOWED:
        raise Blocked("MESSAGE_NOT_READONLY_ALLOWLISTED")
    return json.dumps({"payloadType":code,"clientMsgId":"read-only-"+str(code),
                       "payload":fields},separators=(",",":"))

def read_message(raw, code, aid=None):
    if not isinstance(raw,str) or len(raw)><num>:
        raise Blocked("PROTOCOL_RESPONSE_SIZE_OR_TYPE_INVALID")
    obj=json.loads(raw)
    if not isinstance(obj,dict):
        raise Blocked("PROTOCOL_RESPONSE_NOT_OBJECT")
    response_code=obj.get("payloadType")
    if response_code in (2142,50):
        data=obj.get("payload")
        error = data.get("errorCode") if isinstance(data,dict) else None
        if error=="CH_ACCESS_TOKEN_INVALID":
            raise Blocked("ACCESS_TOKEN_INVALID_RECONNECT_REQUIRED")
        raise Blocked("CTRADER_REJECTED_READONLY_REQUEST")
    if response_code!=EXPECT[code]:
        raise Blocked("UNEXPECTED_RESPONSE_TYPE")
    # Spotware ProtoOAApplicationAuthRes (2101) is an empty Protobuf:
    # its serialized JSON response may OMIT the entire 'payload' field.
    # This is valid ONLY for 2101. Account replies remain strict.
    payload=obj.get("payload")
    if code==2100 and payload is None:
        return {}
    if not isinstance(payload,dict):
        raise Blocked("BROKER_RESPONSE_PAYLOAD_MISSING_STAGE_"+str(code))
    if aid is not None and str(payload.get("ctidTraderAccountId"))!=str(aid):
        raise Blocked("CROSS_ACCOUNT_RESPONSE_BLOCKED_STAGE_"+str(code))
    return payload

async def request(ws, code, fields, aid=None):
    await ws.send(message(code,fields))
    try:
        raw=await asyncio.wait_for(ws.recv(),timeout=10)
    except asyncio.TimeoutError:
        raise Blocked("BROKER_RESPONSE_TIMEOUT_STAGE_"+str(code)) from None
    try:
        return read_message(raw,code,aid)
    except Blocked as exc:
        # Errors are fixed strings, never raw broker descriptions/token values.
        raise Blocked("STAGE_"+str(code)+"_"+str(exc)) from None
    except (ValueError,TypeError):
        raise Blocked("INVALID_JSON_STAGE_"+str(code)) from None

async def probe():
    app,view,aid=preflight()
    async with websockets.connect(WSS,open_timeout=7,close_timeout=3,
                                  max_size=<num>,ping_interval=None) as ws:
        await request(ws,2100,{"clientId":app["client_id"],
                               "clientSecret":app["client_secret"]})
        await request(ws,2102,{"ctidTraderAccountId":aid,
                               "accessToken":view["access_token"]},aid)
        trader=await request(ws,2121,{"ctidTraderAccountId":aid},aid)
        rec=await request(ws,2124,{"ctidTraderAccountId":aid},aid)
        symbols=await request(ws,2114,{"ctidTraderAccountId":aid},aid)
    profile=trader.get("trader")
    if not isinstance(profile,dict):
        raise Blocked("TRADER_PROFILE_INVALID")
    # Proto2 JSON may omit zero-length repeated fields entirely.
    positions=rec.get("position",[])
    orders=rec.get("order",[])
    broker_symbols=symbols.get("symbol",[])
    if not isinstance(positions,list) or not isinstance(orders,list):
        raise Blocked("POSITIONS_OR_PENDING_ORDERS_RESPONSE_INVALID")
    if not isinstance(broker_symbols,list):
        raise Blocked("BROKER_SYMBOL_LIST_RESPONSE_INVALID")
    # Never echo account IDs, balances, positions, raw fields, or tokens in logs.
    print("DERIV_DEMO_ACCOUNT_READONLY_AUTH_PASS")
    print("BROKER_TRADER_PROFILE_PRESENT=YES")
    print("OPEN_POSITION_COUNT="+str(len(positions)))
    print("PENDING_ORDER_COUNT="+str(len(orders)))
    print("BROKER_SYMBOL_COUNT="+str(len(broker_symbols)))
    print("DERIV_ACCOUNT_BALANCE_DATA_PRESENT="+("YES" if "balance" in profile else "NO"))
    print("NO_ORDERS_SENT; LIVE_DISABLED; SCOPE_VIEW")
    return 0

def main():
    try:
        return asyncio.run(probe())
    except Blocked as exc:
        print("DERIV_DEMO_READONLY_BLOCKED_"+str(exc))
    except (asyncio.TimeoutError, ConnectionError, OSError):
        print("DERIV_DEMO_READONLY_NETWORK_OR_TIMEOUT")
    except Exception:
        print("DERIV_DEMO_READONLY_UNEXPECTED_RESPONSE")
    return 2

if __name__=="__main__":
    raise SystemExit(main())
