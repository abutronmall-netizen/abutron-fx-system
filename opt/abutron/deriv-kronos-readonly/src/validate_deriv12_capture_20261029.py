#!/usr/bin/env python3
"""Fail-closed 12-symbol authenticated Deriv DEMO snapshot audit; read-only."""
import hashlib,json,sys,re,time
from pathlib import Path
ROOT=Path("/var/lib/abutron-deriv-kronos-shadow")
SYMS={"R_10","R_25","R_50","R_75","R_100","CRASH150N","CRASH300N","CRASH600","CRASH1000","BOOM150N","BOOM600","BOOM1000"}
TFS={"M1","M5","M15","H1","H4","D1"}
def validate(path):
 path=Path(path)
 if path.is_symlink() or not re.fullmatch(r"snapshot_20\d{6}T\d{6}Z",path.name) or path.parent!=ROOT:
  raise ValueError("INVALID_SNAPSHOT_LOCATION")
 manifest=path/"manifest.json"
 if manifest.is_symlink() or not manifest.is_file():raise ValueError("INVALID_MANIFEST")
 doc=json.loads(manifest.read_text())
 expect={"provider":"DERIV_CTRADER_DEMO","permission":"SCOPE_VIEW","purpose":"RESEARCH_SHADOW_NO_BROKER_ORDERS",
         "expected_symbols":12,"original_broker_data_only":True,"execution_authorized":False}
 for key,value in expect.items():
  if doc.get(key)!=value:raise ValueError("MANIFEST_POLICY_"+key)
 if set(doc.get("timeframes",[]))!=TFS:raise ValueError("BAD_TIMEFRAMES")
 records=doc.get("records")
 if not isinstance(records,list) or len(records)!=72:raise ValueError("RECORD_COUNT_NOT_72")
 seen=set();good=0;daily_unverified=0
 for row in records:
  if not isinstance(row,dict):raise ValueError("BAD_RECORD")
  key=(row.get("timeframe"),row.get("symbol"))
  if key[0] not in TFS or key[1] not in SYMS or key in seen:raise ValueError("UNAPPROVED_OR_DUPLICATE_SYMBOL")
  seen.add(key)
  if row.get("status")=="BROKER_ROWS_VERIFIED":
   p=path/(key[0]+"_"+key[1]+".csv")
   if p.is_symlink() or not p.is_file() or p.stat().st_size<100:raise ValueError("MISSING_BROKER_CSV")
   if hashlib.sha256(p.read_bytes()).hexdigest()!=row.get("sha256"):raise ValueError("BROKER_FILE_HASH_MISMATCH")
   if row.get("source")!="AUTHENTICATED_DERIV_CTRADER_DEMO_ACCOUNT" or row.get("no_synthetic_bars") is not True:
    raise ValueError("BROKER_ORIGIN_NOT_VERIFIED")
   good+=1
  elif key[0]=="D1" and row.get("status")=="UNVERIFIED_BAR_NOT_CLOSED_OR_OUTSIDE_WINDOW":
   daily_unverified+=1
  else:raise ValueError("UNVERIFIED_NON_DAILY_BROKER_SET")
 if seen!={(t,s) for t in TFS for s in SYMS}:raise ValueError("INCOMPLETE_REGISTRY")
 if (good,daily_unverified) not in ((72,0),(60,12)):raise ValueError("UNAPPROVED_DATA_COMPLETENESS")
 if any("BOOM300" in p.name.upper().replace(" ","") for p in path.iterdir()):raise ValueError("BOOM300_DATA_PRESENT")
 if doc.get("asof_utc") is None:raise ValueError("ASOF_MISSING")
 return good
if __name__=="__main__":
 try:
  n=validate(sys.argv[1]);print("DERIV12_VIEW_ONLY_SNAPSHOT_VALIDATED",f"{n}/72",flush=True)
 except Exception as exc:
  print("DERIV12_SNAPSHOT_REJECTED",type(exc).__name__,str(exc)[:95],flush=True)
  sys.exit(2)
