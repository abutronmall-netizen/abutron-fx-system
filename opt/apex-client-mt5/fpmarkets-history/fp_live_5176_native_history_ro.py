#!/usr/bin/env python3
"""LIVE ****5176 (any account currency): independently account-bound broker-native read-only history parser.
This code has NO MT5 order calls, NO database writes, and NO CRM toggles.
An installed, session-bound read-only MT5 indicator must produce the export first.
"""
from pathlib import Path
import os,stat,time,json,hashlib,sqlite3,math,sys,re
CID="9928f<num>f81c2f00d1e86aaa3d5"
SERVER="FPMarketsSC-Live"
HOME=Path("/var/lib/private/abutron-client-mt5-"+CID)
EX5=HOME/"terminal/MQL5/Indicators/ABUTRON/AbutronFPLiveHistory5176.ex5"
EX5_SHA="559b849431cc85ab38513b16dee2d42ba5b5c7368f904535ebfb43c826897f11"
SCHEMA="abutron.fp5176.live_history.readonly.v1"
MAGIC="ABUTRON_FP_ACCOUNT_HISTORY_V1"
MAX_SOURCE_BYTES=<num>

def demand(value,code):
    if not value:raise ValueError(code)

def decimal_number(raw):
    v=float(raw)
    demand(math.isfinite(v),"INVALID_OR_NONFINITE_NUMBER")
    return v

def uint(s):
    i=int(s)
    demand(str(i)==str(s) and i>=0,"INVALID_UNSIGNED_INTEGER")
    return i

def guarded_bytes(p):
    st=p.lstat()
    demand(stat.S_ISREG(st.st_mode) and 100<=st.st_size<=MAX_SOURCE_BYTES,"FILE_ABSENT_OR_UNEXPECTED_SIZE")
    fd=os.open(p,os.O_RDONLY|getattr(os,"O_NOFOLLOW",0))
    try:
        before=os.fstat(fd)
        body=os.read(fd,MAX_SOURCE_BYTES+1)
        after=os.fstat(fd)
    finally:os.close(fd)
    demand((before.st_ino,before.st_mtime_ns,before.st_size)==
           (after.st_ino,after.st_mtime_ns,after.st_size) and len(body)==before.st_size,
           "FILE_MUTATED_DURING_READ")
    return body

def parse_native(payload,nonce,owner,login,now):
    demand(isinstance(payload,bytes) and len(payload)<=MAX_SOURCE_BYTES,"UNTRUSTED_BYTES")
    lines=payload.decode("utf-8-sig").splitlines()
    demand(len(lines)>=21,"SHORT_NATIVE_EXPORT")
    demand(lines[:6]==[MAGIC,nonce,owner,SERVER,login,"LIVE"],"LIVE_IDENTITY_MISMATCH")
    stamp=uint(lines[6])
    demand(-30<=now-stamp<=140,"EXPORT_TIME_STALE")
    offset=int(lines[7])
    demand(abs(offset-7200)<=30,"SERVER_CLOCK_OFFSET_UNVERIFIED")
    currency=lines[8]
    demand(bool(re.fullmatch(r"[A-Z0-9]{3,12}",currency)),"WRONG_BROKER_ACCOUNT_CURRENCY")
    money=[decimal_number(v) for v in lines[9:14]]
    demand(money[0]>=0 and money[1]>=0 and money[2]>=0 and money[3]>=0,"ACCOUNT_VALUES_INVALID")
    counts=[uint(x) for x in lines[14:17]]
    demand(counts[0]<=500 and counts[1]<=500 and counts[2]<=10000,"EXPORT_COUNTS_OVER_LIMIT")
    begin,end=uint(lines[17]),uint(lines[18])
    demand(0<end-begin<=91*86400,"HISTORY_WINDOW_UNVERIFIED")
    demand(end-offset<=now+<num> and end-offset>=now-86400,"BROKER_HISTORY_CLOCK_STALE_OR_AHEAD")
    demand(lines[19]=="BROKER_NATIVE_NO_ORDER_FUNCTIONS","NOT_READONLY_NATIVE_EXPORT")
    demand(lines[-1]=="END\t"+"\t".join(str(v) for v in counts),"END_SENTINEL_INVALID")
    data=lines[20:-1]
    demand(len(data)==sum(counts),"RECORDS_DO_NOT_MATCH_COUNTS")
    seen={"P":set(),"O":set(),"D":set()}
    positions=[];orders=[];deals=0
    for record in data:
        parts=record.split("\t");kind=parts[0]
        demand(kind in seen and len(parts)=={"P":13,"O":11,"D":15}.get(kind),"RECORD_SCHEMA_INVALID")
        ticket=uint(parts[1]);demand(ticket>0 and ticket not in seen[kind],"DUPLICATE_TICKET")
        seen[kind].add(ticket)
        if kind=="P":
            _,_,sym,side,qty,opened,current,sl,tp,pnl,swap,tm,upd=parts
            demand(1<=len(sym)<=60 and side in ("0","1"),"POSITION_TYPE_INVALID")
            vals=[decimal_number(v) for v in (qty,opened,current,sl,tp,pnl,swap)]
            demand(vals[0]>0 and vals[1]>0 and vals[2]>0 and vals[3]>=0 and vals[4]>=0,"POSITION_NUMERIC_INVALID")
            demand(uint(tm)<=uint(upd),"POSITION_TIME_INVALID")
            positions.append({"ticket":str(ticket),"symbol":sym,
                    "side":"BUY" if side=="0" else "SELL","volume":vals[0],
                    "open_price":vals[1],"current_price":vals[2],
                    "stop_loss":vals[3],"take_profit":vals[4]})
        elif kind=="O":
            _,_,sym,otype,state,initial,left,price,sl,tp,created=parts
            demand(1<=len(sym)<=60,"ORDER_SYMBOL_INVALID")
            vals=[decimal_number(v) for v in (initial,left,price,sl,tp)]
            demand(vals[0]>0 and vals[1]>=0,"ORDER_VOLUME_INVALID")
            uint(otype);uint(state);uint(created)
            orders.append({"ticket":str(ticket),"symbol":sym,"remaining_volume":vals[1],
                           "stop_loss":vals[3],"take_profit":vals[4]})
        else:
            for x in (parts[2],parts[3],parts[4],parts[5],parts[6],parts[7]):uint(x)
            demand(len(parts[8])<=60,"DEAL_SYMBOL_INVALID")
            for x in parts[9:15]:decimal_number(x)
            deals+=1
    demand([len(positions),len(orders),deals]==counts,"BROKER_COUNTS_UNVERIFIED")
    return {"schema":SCHEMA,"account_masked":"••••"+login[-4:],"account":login,"currency":currency,"status":"BROKER_HISTORY_VERIFIED",
            "snapshot_timestamp":stamp,"source_sha256":hashlib.sha256(payload).hexdigest(),
            "balance":money[0],"equity":money[1],"margin":money[2],
            "free_margin":money[3],"profit":money[4],
            "balance_native":money[0],"equity_native":money[1],
            "open_positions":positions,
            "pending_orders":orders,"deals_90_days":deals,
            "risk_calculation_verified":False,"live_execution_authorized":False,
            "note":"Raw native broker positions/deals in account currency. Owner risk and broker-native OrderCalcProfit still required."}

def current(now=None):
    now=time.time() if now is None else now
    with sqlite3.connect("file:/var/lib/apex-signup/accounts.sqlite3?mode=ro",uri=True) as db:
        row=db.execute("SELECT account_reference,environment,broker_server,status FROM apex_mt5_connections WHERE id=?",(CID,)).fetchone()
    demand(row is not None and isinstance(row[0],str) and row[0].isdigit() and row[0].endswith("5176")
           and row[1:4]==("LIVE",SERVER,"CONNECTED"),"CRM_ACCOUNT_NOT_CONNECTED")
    login=row[0]
    health=HOME/"worker-health.json"
    h=json.loads(guarded_small(health,10000).decode())
    demand(h.get("id")==CID and h.get("server")==SERVER and h.get("mode")=="LIVE"
           and h.get("broker")=="FP Markets" and h.get("status")=="CONNECTED"
           and h.get("heartbeat_fresh") is True,"WORKER_NATIVE_AUTH_MISSING")
    nonce=h.get("nonce");owner=h.get("proof_owner")
    demand(isinstance(nonce,str) and len(nonce)==32 and all(c in "0123456789abcdef" for c in nonce)
           and isinstance(owner,str) and len(owner)==36,"SESSION_IDENTITY_INVALID")
    hb=HOME/"terminal/MQL5/Files"/("ABUTRON_SESSION_HEARTBEAT_V1_"+nonce+".txt")
    demand(-15<=now-hb.stat().st_mtime<=20,"NATIVE_HEARTBEAT_NOT_FRESH")
    expected=["ABUTRON_MT5_NATIVE_HEARTBEAT_V1",nonce,owner,"FP_MARKETS",SERVER,"LIVE","CONNECTED","NO_ORDER_FUNCTIONS"]
    demand(hb.read_text(encoding="utf-8-sig").splitlines()==expected,"NATIVE_BROKER_HEARTBEAT_INVALID")
    demand(hashlib.sha256(guarded_bytes(EX5)).hexdigest()==EX5_SHA,"INDICATOR_NOT_INSTALLED_OR_BINARY_MISMATCH")
    f=HOME/"terminal/MQL5/Files"/("ABUTRON_FP_ACCOUNT_HISTORY_V1_"+nonce+".txt")
    demand(-15<=now-f.stat().st_mtime<=45,"HISTORY_EXPORT_MISSING_OR_STALE")
    return parse_native(guarded_bytes(f),nonce,owner,login,now)

def guarded_small(p,max_size):
    st=p.lstat()
    demand(stat.S_ISREG(st.st_mode) and 10<=st.st_size<=max_size,"SMALL_PROOF_INVALID")
    fd=os.open(p,os.O_RDONLY|getattr(os,"O_NOFOLLOW",0))
    try: return os.read(fd,max_size+1)
    finally:os.close(fd)

if __name__=="__main__":
    try:
        r=current()
        r.pop("account",None)
        print(json.dumps(r,sort_keys=True))
    except (OSError,ValueError,OverflowError,IndexError,UnicodeError,sqlite3.Error) as exc:
        print(json.dumps({"schema":SCHEMA,"status":"HOLD","reason":str(exc)[:180],
                          "live_execution_authorized":False,"orders_submitted":0},sort_keys=True))
