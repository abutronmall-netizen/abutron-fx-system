"""ABUTRON client portal: Ultima Markets LIVE status for the SUPERADMIN (AF-127, David Walker 9 Dec 2026 03:21 SAST).
Read-only. Returns only a masked account number and a connection/trading state; never balances, passwords or full logins."""
import json,time
import abutron_mt5_portal_adapter as A
CID="f5cc65f382154bf915ffcfd3238c1c60"
STATUS="/var/lib/abutron-ultima-status/status.json"
SERVERS=["UltimaMarkets-Live 1","UltimaMarkets-Live 2","UltimaMarkets-Live"]
def status(db_connect,owner):
    with db_connect() as c:
        row=c.execute("SELECT account_reference,broker_server,status FROM apex_mt5_connections WHERE id=? AND account_id=?",(CID,owner)).fetchone()
    base={"broker":"Ultima Markets","environment":"LIVE","servers":SERVERS}
    if not row or row[2]=="DISCONNECTED":
        return {**base,"state":"WAITING_FOR_LOGIN","label":"Waiting for login details","account_masked":None,"broker_server":None}
    masked="••••"+str(row[0])[-4:]
    st=row[2];cat=None
    try:
        x=A.rpc({"op":"status","owner":owner,"connection_id":CID},timeout=4)
        if x.get("ok"):
            st={"NOT_CONNECTED":"ERROR"}.get(x.get("connection_status"),x.get("connection_status") or st);cat=x.get("failure_category")
    except (OSError,ValueError,TypeError):pass
    if st=="CONNECTING":
        state,label="LOGGING_IN","Logging in — waiting for the broker"
    elif st=="CONNECTED":
        trading=False;reason=""
        try:
            with open(STATUS) as f:d=json.load(f)
            hit=[v for v in d.get("accounts",{}).values() if v.get("cid")==CID]
            trading=bool(hit and hit[0].get("trading") is True and time.time()-int(d.get("t",0))<60)
            reason=str((hit[0].get("reason") if hit else "") or "")
        except (OSError,ValueError,TypeError,KeyError):pass
        state,label=("TRADING","Connected — trading") if trading else (("CONNECTED","Connected — automatic trading is OFF (use the switch in Trading accounts)") if reason.startswith("PORTAL_SWITCH") else ("CONNECTED","Connected — not trading yet"))
    else:
        label={"BROKER_AUTH_INVALID_ACCOUNT":"Login failed — Ultima rejected the account number, password or server",
               "BROKER_AUTH_TIMEOUT":"Login failed — the broker did not confirm the login in time",
               "BROKER_SESSION_LOST":"Session lost — re-enter the login details"}.get(cat,"Login failed — re-enter the login details")
        state="LOGIN_FAILED"
    return {**base,"state":state,"label":label,"account_masked":masked,"broker_server":row[1]}
