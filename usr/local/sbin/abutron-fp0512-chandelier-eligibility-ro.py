#!/usr/bin/python3
"""Issue44 FP DEMO native Chandelier 1R *read-only* potential eligibility.

NO orders, NO stop amendments, NO activation decisions. This only records
whether authentic current broker-native positions might meet the minimum 1R
profit hurdle. It cannot certify ATR, stops/freeze levels, actual broker
amendment or historical equity. All status is root-private.
"""
from pathlib import Path
import datetime as dt
import hashlib
import json
import math
import os
import stat
import sys
import tempfile
import time

CID="35b81a287b6a030f2f46ff426b135e6c"
BROKER=Path("/var/lib/apex-signup/fp-native-history")/(CID+".json")
ROOT=Path("/var/lib/private/abutron-client-mt5-"+CID)
OUT=Path("/var/lib/abutron-fp0512-native-receipt-archive")
REPORT=OUT/"chandelier-eligibility-latest.json"
MAGIC=<num>
SYMBOLS={"XAUUSD.r","BTCUSD","EURUSD.r","GBPUSD.r","USDJPY.r","AUDUSD.r","US100","US30","US500","GER40","XTIUSD","USDCHF.r","NZDUSD.r"}

def safe_read(path,max_bytes):
 st=path.lstat()
 if (not stat.S_ISREG(st.st_mode) or path.is_symlink() or
     st.st_nlink!=1 or st.st_size<2 or st.st_size>max_bytes):
  raise ValueError("NOT_A_TRUSTED_SOURCE_FILE")
 fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC)
 try:
  a=os.fstat(fd);data=os.read(fd,max_bytes+1);b=os.fstat(fd)
  if (len(data)!=a.st_size or
      (a.st_dev,a.st_ino,a.st_size,a.st_mtime_ns)!=(b.st_dev,b.st_ino,b.st_size,b.st_mtime_ns)):
   raise ValueError("NATIVE_SOURCE_CHANGED")
  return data
 finally:os.close(fd)

def positive(value):
 try:
  x=float(value)
  return x if math.isfinite(x) and x>0 else None
 except (TypeError,ValueError):return None

def inspect_position(p,proof):
 # Source is a native broker position and an authentic 19-line immutable EA
 # position evidence record. Do not infer trading authority from either.
 if (p.get("symbol") not in SYMBOLS or p.get("side") not in ("BUY","SELL")
     or ("magic" in p and p.get("magic")!=MAGIC)):
  return None
 # The FP native exporter omits the magic field. Do NOT invent it: the
 # independently bound MQL bridge evidence was emitted only after checking
 # the original entry-deal MAGIC and native position MAGIC against MAGIC.
 side=p["side"];opening=positive(p.get("open_price"));current=positive(p.get("current_price"))
 sl=positive(p.get("stop_loss"));tp=positive(p.get("take_profit"))
 vol=positive(p.get("volume"));risk=positive(proof[14]) if proof else None
 if any(v is None for v in (opening,current,sl,tp,vol,risk)):return None
 if proof[16]!="OPEN_PROTECTED" or proof[5]!=p["symbol"] or proof[6]!=side:
  return None
 if str(p.get("ticket"))!=proof[9] or abs(float(proof[10])-vol)>0.<num>:return None
 if abs(float(proof[12])-sl)>0.<num> or abs(float(proof[13])-tp)>0.<num>:return None
 if side=="BUY":
  favorable=current>opening
  geometry=sl<tp and opening<tp
 else:
  favorable=current<opening
  geometry=sl>tp and opening>tp
 if not geometry:return None
 cash=float(p.get("floating_profit_usd",float("nan")))
 if not math.isfinite(cash):return None
 distance=abs(sl-opening)
 price_r=(abs(current-opening)/distance if favorable and distance>0 else 0.0)
 # Source has 1R broker stop-risk; both favorable price and current native
 # floating P&L must clear the hurdle. It remains only a candidate.
 candidate=(price_r>=1.0 and cash>=risk and favorable)
 return {"symbol":p["symbol"],"side":side,
         "position_ref_sha256":hashlib.sha256(str(p["ticket"]).encode()).hexdigest(),
         "broker_native_stop_risk_usd":round(risk,2),
         "broker_current_floating_profit_usd":round(cash,2),
         "favorable_price_move_R":round(price_r,4),
         "at_least_1r_candidate_not_chandelier_certified":candidate,
         "broker_protective_sl_tp_present":True}

def read_current():
 h_path=ROOT/"worker-health.json"
 health=json.loads(safe_read(h_path,30000))
 if (time.time()-h_path.stat().st_mtime>45 or
     health.get("status")!="CONNECTED" or health.get("heartbeat_fresh") is not True or
     health.get("broker")!="FP Markets" or health.get("mode")!="DEMO" or
     health.get("server")!="FPMarketsSC-Demo" or health.get("id")!=CID):
  raise ValueError("FP_DEMO_0512_WORKER_NOT_BROKER_ATTESTED_FRESH")
 if time.time()-BROKER.stat().st_mtime>45:
  raise ValueError("NATIVE_BROKER_HISTORY_STALE")
 data=json.loads(safe_read(BROKER,5_000_000))
 if (data.get("history_verified_from_mt5") is not True or
     data.get("environment")!="DEMO" or data.get("broker")!="FP Markets" or
     data.get("pending_orders_count")!=0 or
     data.get("open_positions_count")!=len(data.get("positions",[]))):
  raise ValueError("BROKER_HISTORY_UNAUTHENTIC_OR_PENDING")
 folder=ROOT/"terminal/MQL5/Files/ABUTRON_FP/evidence"
 results=[]
 for pos in data["positions"]:
  # Find only an original authenticated native evidence record for the exact
  # *current* broker position, not a cached or merely inferred stop.
  match=None
  files=list(folder.glob("*.txt"))
  if len(files)>1000:raise ValueError("NATIVE_EVIDENCE_DIRECTORY_OVER_BOUNDS")
  for file in files:
   try:
    raw=safe_read(file,12000)
    parts=raw.decode("utf-8-sig").splitlines()
    if (len(parts)==19 and parts[0]=="APEX_FP_BROKER_POSITION_V1"
        and file.name==parts[1]+".txt"
        and parts[2]==health.get("nonce")
        and parts[3]=="<num>" and parts[4]=="FPMarketsSC-Demo"
        and str(pos.get("ticket"))==parts[9]):
     receipt=ROOT/"terminal/MQL5/Files/ABUTRON_FP/receipts"/file.name
     rr=safe_read(receipt,3000).decode("utf-8-sig").splitlines()
     if (len(rr)!=10 or rr[:3]!=["APEX_FP_NATIVE_V1",parts[1],"ACK"]
         or rr[4]!=parts[7] or rr[5]!=parts[8]
         or rr[7:]!=[parts[2],parts[3],parts[4]]):
      continue
     broker_entry=any(str(d.get("order_id"))==parts[7] and
                      str(d.get("ticket"))==parts[8] and
                      str(d.get("position_id"))==parts[9] and
                      d.get("entry")=="IN" and d.get("symbol")==parts[5] and
                      d.get("side")==parts[6]
                      for d in data["trade_deals"])
     if not broker_entry:continue
     match=parts
     break
   except (OSError,UnicodeError,ValueError):
    continue
  x=inspect_position(pos,match)
  if x is not None:results.append(x)
 return {"schema":"abutron.issue44.fp0512.native_1r_readonly_eligibility.v1",
         "checked_at_utc":dt.datetime.now(dt.timezone.utc).isoformat(),
         "account_masked":"••••0512","environment":"DEMO",
         "status":("AT_LEAST_ONE_R_POTENTIAL_CANDIDATE_ONLY" if
                   any(x["at_least_1r_candidate_not_chandelier_certified"] for x in results)
                   else "NO_NATIVE_1R_CHANDELIER_TEST_CANDIDATE"),
         "broker_positions_open":data["open_positions_count"],
         "positions_with_complete_native_protected_evidence":len(results),
         "candidates":results,
         "new_trades_sent":0,"broker_sltp_amendments_sent":0,
         "broker_chandelier_amendment_certified":False,
         "native_ATR_and_stops_freeze_eligibility_certified":False,
         "owner_risk_or_execution_gate_modified":False,
         "live_or_CRM_modified":False}

def emit(report):
 if OUT.is_symlink() or not OUT.is_dir() or OUT.stat().st_uid!=0 or OUT.stat().st_mode&0o077:
  raise ValueError("ROOT_PRIVATE_OUTPUT_INVALID")
 fd,p=tempfile.mkstemp(dir=OUT,prefix=".chandelier-eligibility-")
 try:
  with os.fdopen(fd,"w") as f:
   os.fchmod(f.fileno(),0o600)
   json.dump(report,f,sort_keys=True,allow_nan=False)
   f.write("\n");f.flush();os.fsync(f.fileno())
  os.replace(p,REPORT)
 finally:
  if os.path.lexists(p):os.unlink(p)

def selftest():
 proof=[""]*19
 proof[5]="GER40";proof[6]="SELL";proof[9]="123456789";proof[10]="1.52"
 proof[12]="25757.55";proof[13]="25604.85";proof[14]="85.15";proof[16]="OPEN_PROTECTED"
 p={"symbol":"GER40","side":"SELL","ticket":123456789,"magic":MAGIC,"open_price":25706.65,
    "current_price":25630.0,"stop_loss":25757.55,"take_profit":25604.85,
    "volume":1.52,"floating_profit_usd":95.0}
 x=inspect_position(p,proof)
 assert x and x["at_least_1r_candidate_not_chandelier_certified"]
 for mutation in ({"current_price":25730.0},{"floating_profit_usd":1.0},
                  {"magic":1},{"stop_loss":25760.0},{"side":"BUY"}):
  bad={**p,**mutation}
  result=inspect_position(bad,proof)
  assert result is None or result["at_least_1r_candidate_not_chandelier_certified"] is False
 print("FOCUSED_NATIVE_1R_MONITOR_TESTS",6,"PASS",True)

def main():
 if sys.argv[1:]==["--selftest"]:selftest();return
 if sys.argv[1:]!=["--once"]:
  raise SystemExit("Usage: --once or --selftest")
 try:emit(read_current())
 except (OSError,TypeError,ValueError,json.JSONDecodeError) as e:
  emit({"schema":"abutron.issue44.fp0512.native_1r_readonly_eligibility.v1",
        "status":"NATIVE_SOURCE_UNVERIFIED_NOT_ELIGIBLE",
        "checked_at_utc":dt.datetime.now(dt.timezone.utc).isoformat(),
        "reason":type(e).__name__,
        "new_trades_sent":0,"broker_sltp_amendments_sent":0,
        "broker_chandelier_amendment_certified":False,
        "live_or_CRM_modified":False})
if __name__=="__main__":main()
