#!/usr/bin/env python3
"""APEX isolated native MT5 DEMO broker-identity gateway.

Private UNIX socket; only apexsignup UID accepted; no TCP; no secrets in logs.
Always returns no trading authority. This is NOT a persistent broker session.
No customer HTTP password endpoint is installed by this service.
"""
from __future__ import annotations
import asyncio
import json
import os
import pathlib
import pwd
import socket
import struct
import sys

SOCKET_SCHEMA="APEX_MT5_PRIVATE_DEMO_V1"
VERIFIER="/var/lib/abutron-mt5-verify/native-v6/native_isolated_demo_login_v6.py"
ALLOWED={
    ("Deriv","Deriv-Demo"): "DERIV_BVI",
    ("IC Markets","ICMarketsSC-Demo"): "IC_MARKETS",
    ("FP Markets","FPMarketsSC-Demo Server"): "FP_MARKETS",
}
MAX_PACKET=1800
VERIFY_ENABLED=os.environ.get("APEX_PRIVATE_MT5_ALLOW_VERIFY")=="1"
SAFE_NATIVE_DIAGNOSTICS=frozenset((
 "NO_TERMINAL_JOURNAL","TERMINAL_STARTED_NO_SCRIPT_PROOF",
 "BROKER_AUTHORIZATION_SEEN_NO_SCRIPT_PROOF","BROKER_AUTH_REJECTION_OBSERVED",
 "MQL5_SCRIPT_STARTED_NO_PROOF","MCP_BIND_CONFLICT",
 "METAEDITOR_UPDATE_REQUIRED","NO_BROKER_AUTHORIZATION_OBSERVED",
 "NO_MQL5_PROOF_AFTER_TERMINAL_EXIT","UNCLASSIFIED_NATIVE_FAILURE"
))
def classify_safe_native(result):
    # Provider's native verifier returns bounded enums, never raw log text.
    result_code=result.get("result")
    diag=result.get("diagnostic_class")
    if diag=="BROKER_AUTH_REJECTION_OBSERVED":return "BROKER_AUTH_REJECTED"
    if diag=="METAEDITOR_UPDATE_REQUIRED":return "VERIFIER_METAEDITOR_UPDATE"
    if diag=="MCP_BIND_CONFLICT":return "VERIFIER_RUNTIME_CONFLICT"
    if diag=="BROKER_AUTHORIZATION_SEEN_NO_SCRIPT_PROOF":return "BROKER_AUTH_SEEN_PROOF_MISSING"
    if result_code=="ISOLATED_WINE_PREFIX_NOT_READY":return "VERIFIER_STARTUP_FAILED"
    if result_code=="NATIVE_DEMO_TIMEOUT":return "VERIFIER_TIMEOUT"
    if result_code=="PRIVATE_NATIVE_VERIFIER_DENIED":return "VERIFIER_SECURITY_DENIED"
    if diag in SAFE_NATIVE_DIAGNOSTICS:return "NATIVE_PROOF_MISSING"
    return "NATIVE_VERIFICATION_INCONCLUSIVE"

def blocked(reason):
    return {"schema":SOCKET_SCHEMA,"ok":False,"reason":reason,
            "broker_authenticated":False,"account_linked":False,"trading_authorized":False}

def guarded_packet(raw, uid):
    if uid!=pwd.getpwnam("apexsignup").pw_uid:
        return None,blocked("UNAUTHORIZED_PEER")
    if not raw or len(raw)>MAX_PACKET or not raw.endswith(b"\n"):
        return None,blocked("INVALID_REQUEST")
    try:
        item=json.loads(raw)
    except (UnicodeError,ValueError):
        return None,blocked("INVALID_JSON")
    if type(item) is not dict:
        return None,blocked("INVALID_REQUEST")
    if item=={"op":"ping"}:
        return None,{"schema":SOCKET_SCHEMA,"ok":True,
                     "service":"apex_private_mt5_gateway",
                     "broker_authenticated":False,"account_linked":False,
                     "trading_authorized":False,
                     "demo_brokers":["Deriv","IC Markets","FP Markets"],
                     "verify_enabled":VERIFY_ENABLED}
    if not VERIFY_ENABLED:
        return None,blocked("PRIVATE_VERIFY_NOT_ENABLED")
    if set(item)!={"op","owner_id","broker","server","login","password","mode"} or item.get("op")!="verify":
        return None,blocked("INVALID_FIELDS")
    if any(type(v) is not str for v in item.values()):
        return None,blocked("INVALID_TYPES")
    import re,uuid
    try:
        parsed=uuid.UUID(item["owner_id"])
        if parsed.version!=4 or str(parsed)!=item["owner_id"]:raise ValueError()
    except (ValueError,TypeError):
        return None,blocked("INVALID_OWNER_ID")
    if item["mode"]!="DEMO" or (item["broker"],item["server"]) not in ALLOWED:
        return None,blocked("UNSUPPORTED_BROKER_SERVER_OR_LIVE")
    if not re.fullmatch(r"[0-9]{4,20}",item["login"]):
        return None,blocked("INVALID_LOGIN")
    secret=item["password"]
    if not (1<=len(secret)<=160) or any(ord(ch)<32 for ch in secret):
        return None,blocked("INVALID_PASSWORD")
    native={k:v for k,v in item.items() if k not in ("op","broker")}
    native["broker"]=ALLOWED[(item["broker"],item["server"])]
    return native,None

async def handle(reader,writer):
    try:
        soc=writer.get_extra_info("socket")
        if soc is None:raise ValueError("NO_SOCKET")
        creds=soc.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12)
        _,uid,_=struct.unpack("3i",creds)
        # Rate limiting is required at the owner-bound APEX MFA HTTP gateway;
        # this private service accepts only the trusted APEX application UID.
        payload=await asyncio.wait_for(reader.readline(),timeout=5)
        body,response=guarded_packet(payload,uid)
        if body is not None:
            # Never use shell; no MT5 on the owner trading prefix; native worker
            # has its own per-attempt disposable Wine prefix.
            proc=await asyncio.create_subprocess_exec(
                "/usr/bin/python3",VERIFIER,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                env={"HOME":"/var/lib/abutron-mt5-verify",
                     "PATH":"/usr/bin:/bin","LANG":"C.UTF-8",
                     "PYTHONDONTWRITEBYTECODE":"1"})
            raw=json.dumps(body,separators=(",",":")).encode()+b"\n"
            del body
            try:
                output,_=await asyncio.wait_for(proc.communicate(raw),timeout=96)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                response=blocked("BROKER_LOGIN_TIMEOUT")
            else:
                try:
                    result=json.loads(output)
                    success=(result.get("broker_native_identity_verified") is True and
                             result.get("customer_broker_account_linked") is False and
                             result.get("trading_authorized") is False)
                    response={"schema":SOCKET_SCHEMA,"ok":success,
                        "reason":"NATIVE_IDENTITY_MATCHED" if success else "BROKER_AUTH_NOT_CONFIRMED",
                        "failure_category":"NONE" if success else classify_safe_native(result),
                        "broker_authenticated":success,"account_linked":False,
                        "trading_authorized":False}
                except (ValueError,TypeError,AttributeError):
                    response=blocked("INVALID_NATIVE_RESPONSE")
    except Exception:
        response=blocked("PRIVATE_GATEWAY_ERROR")
    try:
        writer.write(json.dumps(response,separators=(",",":")).encode()+b"\n")
        await asyncio.wait_for(writer.drain(),timeout=2)
    except Exception:
        pass
    finally:
        writer.close()
        try:await writer.wait_closed()
        except Exception:pass

async def main():
    import stat
    expected=pathlib.Path("/var/lib/abutron-mt5-verify")
    if os.geteuid()==0 or os.geteuid()!=expected.stat().st_uid:
        raise SystemExit("WRONG_SERVICE_UID")
    if not pathlib.Path(VERIFIER).is_file():
        raise SystemExit("NATIVE_VERIFIER_MISSING")
    if os.environ.get("LISTEN_FDS")!="1" or int(os.environ.get("LISTEN_PID","0"))!=os.getpid():
        raise SystemExit("SOCKET_ACTIVATION_REQUIRED")
    s=socket.socket(fileno=3)
    if s.family!=socket.AF_UNIX or s.type!=socket.SOCK_STREAM:
        raise SystemExit("INVALID_SOCKET")
    s.setblocking(False)
    server=await asyncio.start_unix_server(handle,sock=s,limit=MAX_PACKET)
    async with server:await server.serve_forever()

if __name__=="__main__":
    asyncio.run(main())
