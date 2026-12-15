#!/usr/bin/python3
"""ABUTRON FP DEMO 0512: read-only immutable Chandelier evidence archival.

Archive native SLTP intent/result/read-back records from the actual broker
terminal. This tool NEVER sends orders, modifies source, or treats a local
'BROKER_SLTP_READBACK_CONFIRMED' line as independent broker certification.
"""
from __future__ import annotations
import ctypes
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import select
import stat
import struct
import sys
import tempfile
import time

CID="35b81a287b6a030f2f46ff426b135e6c"
ROOT=Path("/var/lib/private/abutron-client-mt5-"+CID)
SRC=ROOT/"terminal/MQL5/Files/ABUTRON_FP"
OUT=Path("/var/lib/abutron-fp0512-native-receipt-archive")
ARCHIVIST=Path("/usr/local/sbin/abutron-fp0512-native-receipt-archive-ro")
ARCHIVIST_PIN="09854e84f4ee2674c4c02ee4e96418b74ba12a623fe22c2da24420c4d9e894f5"
GROUPS=("trailing_intents","trailing_results","trailing_proofs")
SCHEMA={
 "trailing_intents":("APEX_FP_NATIVE_TRAIL_INTENT_V1",15),
 "trailing_results":("APEX_FP_NATIVE_TRAIL_RESULT_V1",12),
 "trailing_proofs":("APEX_FP_BROKER_NATIVE_TRAIL_READBACK_V1",15),
}
NATIVE_NAME=re.compile(r"^([1-9][0-9]{0,19})\.([1-9][0-9]{9})\.txt$")
NONCE=re.compile(r"^[a-f0-9]{32}$")
SYMBOLS={"XAUUSD.r","BTCUSD","EURUSD.r","GBPUSD.r","USDJPY.r","AUDUSD.r","US100","US30","US500","GER40","XTIUSD","USDCHF.r","NZDUSD.r"}
MAX_FILES_PER_GROUP=10000
IN_CLOSE_WRITE=0x8
IN_MOVED_TO=0x80
IN_CREATE=0x100
IN_Q_OVERFLOW=0x4000
IN_IGNORED=0x8000
IN_ONLYDIR=0x<num>
EVENT=struct.Struct("iIII")

def pinned():
 st=ARCHIVIST.lstat()
 if (not stat.S_ISREG(st.st_mode) or st.st_uid!=0
     or st.st_mode&0o022 or ARCHIVIST.is_symlink()
     or hashlib.sha256(ARCHIVIST.read_bytes()).hexdigest()!=ARCHIVIST_PIN):
  raise ValueError("ORIGINAL_ARCHIVIST_IDENTITY_OR_SHA_INVALID")
 return runpy.run_path(str(ARCHIVIST),run_name="issue44_import_pinned_immutable_archive")

def protected_dir(folder,create=False):
 if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
  raise ValueError("UNTRUSTED_ARCHIVE_DIR")
 if create:folder.mkdir(mode=0o700,parents=True,exist_ok=True)
 st=folder.lstat()
 if not stat.S_ISDIR(st.st_mode) or st.st_uid!=0 or st.st_mode&0o077:
  raise ValueError("ARCHIVE_PERMISSION_INVALID")
 return folder

def current_nonce(mod,health=None):
 p=health or ROOT/"worker-health.json"
 if time.time()-p.stat().st_mtime>60:
  raise ValueError("NATIVE_FP_DEMO_HEALTH_STALE")
 d=json.loads(mod["secure_regular_bytes"](p,30000))
 nonce=d.get("nonce")
 if (d.get("id")!=CID or d.get("broker")!="FP Markets"
     or d.get("server")!="FPMarketsSC-Demo" or d.get("mode")!="DEMO"
     or d.get("status")!="CONNECTED"
     or d.get("heartbeat_fresh") is not True
     or not isinstance(nonce,str) or NONCE.fullmatch(nonce) is None):
  raise ValueError("NATIVE_FP0512_CONNECTED_DEMO_IDENTITY_REQUIRED")
 return nonce

def integer(t,min_value=0):
 if not isinstance(t,str) or not t.isdecimal() or len(t)>20:
  raise ValueError("INVALID_NATIVE_INTEGER")
 n=int(t)
 if n<min_value:raise ValueError("INVALID_NATIVE_INTEGER_RANGE")
 return n

def decimal(t):
 import math
 if not isinstance(t,str) or len(t)>35:raise ValueError("INVALID_NATIVE_FLOAT")
 v=float(t)
 if not math.isfinite(v) or v<=0:raise ValueError("NATIVE_FLOAT_OUT_OF_RANGE")
 return v

def validated_lines(group,name,blob,nonce):
 match=NATIVE_NAME.fullmatch(name)
 if not match or group not in SCHEMA:raise ValueError("TRAILING_NAME_OR_GROUP_INVALID")
 lines=blob.decode("utf-8-sig").splitlines()
 schema,expected_len=SCHEMA[group]
 if len(lines)!=expected_len or lines[0]!=schema:
  raise ValueError("TRAILING_SCHEMA_OR_LENGTH_INVALID")
 if lines[1:4]!=[nonce,"<num>","FPMarketsSC-Demo"]:
  raise ValueError("TRAILING_WRONG_ACCOUNT_OR_SESSION")
 # All three records bind to exact position ticket and fully closed M5 bar.
 if group!="trailing_intents" and (
     integer(lines[4],1)!=int(match.group(1)) or
     integer(lines[5],1)!=int(match.group(2))):
  raise ValueError("TRAILING_RESULT_FILE_ID_MISMATCH")
 if group=="trailing_intents":
  if integer(lines[4],1)!=int(match.group(1)) or integer(lines[8],1)!=int(match.group(2)):
   raise ValueError("TRAILING_INTENT_FILE_ID_MISMATCH")
  integer(lines[5],1)  # original MT5 position identifier
  if lines[6] not in SYMBOLS or lines[7] not in ("BUY","SELL"):
   raise ValueError("TRAILING_INTENT_UNAPPROVED_SYMBOL_OR_SIDE")
  old,new,tp,volume=map(decimal,lines[9:13])
  if (lines[7]=="BUY" and not new>old) or (lines[7]=="SELL" and not new<old):
   raise ValueError("NONMONOTONIC_NATIVE_STOP")
  if lines[7]=="BUY" and not new<tp:raise ValueError("BROKER_TP_GEOMETRY_INVALID")
  if lines[7]=="SELL" and not new>tp:raise ValueError("BROKER_TP_GEOMETRY_INVALID")
  if integer(lines[13]) not in (0,10009):raise ValueError("NATIVE_ORDERCHECK_NOT_VALID")
  integer(lines[14],1)
 elif group=="trailing_results":
  if lines[6] not in ("0","1"):raise ValueError("INVALID_NATIVE_SEND_FLAG")
  integer(lines[7])
  map_values=[decimal(v) for v in lines[8:11]]
  integer(lines[11],1)
 else:
  if lines[6] not in SYMBOLS or lines[7] not in ("BUY","SELL"):
   raise ValueError("TRAILING_PROOF_SYMBOL_OR_SIDE_INVALID")
  old,new,observed,tp=map(decimal,lines[8:12])
  if (lines[7]=="BUY" and new<=old) or (lines[7]=="SELL" and new>=old):
   raise ValueError("TRAILING_PROOF_STOP_NOT_MONOTONIC")
  if integer(lines[12])!=10009 or lines[14]!="BROKER_SLTP_READBACK_CONFIRMED":
   raise ValueError("TRAILING_PROOF_SOURCE_ACK_INVALID")
  integer(lines[13],1)
 return lines

def linked_consistent(group,parts,intent,result=None):
 # A native result/proof MUST have its original intent present, with matching
 # exact account, ticket, bar, old stop and original TP.
 if parts[1:5]!=intent[1:5]:
  raise ValueError("TRAILING_ORIGINAL_INTENT_IDENTITY_MISMATCH")
 if group=="trailing_results":
  if (parts[5]!=intent[8] or parts[8:11]!=intent[9:12]):
   raise ValueError("TRAILING_RESULT_NOT_FOR_ORIGINAL_INTENT")
 elif group=="trailing_proofs":
  if (parts[5]!=intent[8] or parts[6:8]!=intent[6:8] or
      parts[8:10]!=intent[9:11] or parts[11]!=intent[11]):
   raise ValueError("TRAILING_PROOF_NOT_FOR_ORIGINAL_INTENT")
  if not result or result[6]!="1" or integer(result[7])!=10009:
   raise ValueError("TRAILING_PROOF_NATIVE_RESULT_MISSING")
  if parts[10]!=parts[9]:
   raise ValueError("TRAILING_PROOF_NATIVE_SL_NOT_EXACTLY_PROPOSED")
  if parts[12]!=result[7]:raise ValueError("TRAILING_PROOF_RETCODE_MISMATCH")

def source_dir(source,group):
 folder=source/group
 if not folder.exists():return None
 if folder.is_symlink() or not folder.is_dir():raise ValueError("UNSAFE_NATIVE_TRAILING_DIR")
 return folder

def archive_once(mod,*,source=SRC,out=OUT,health=None):
 if source.is_symlink() or not source.is_dir():
  raise ValueError("NATIVE_FP_SOURCE_DIRECTORY_UNAVAILABLE")
 protected_dir(out)
 nonce=current_nonce(mod,health)
 session=protected_dir(out/nonce,create=True)
 lock=out/".lock"
 if lock.is_symlink():raise ValueError("ARCHIVE_LOCK_SYMLINK")
 counts={};created=0
 with lock.open("a+") as l:
  fcntl.flock(l,fcntl.LOCK_EX)
  original={}
  for group in GROUPS:
   folder=source_dir(source,group)
   if folder is None:counts[group]=0;continue
   files=sorted(folder.glob("*.txt"))
   if len(files)>MAX_FILES_PER_GROUP:raise ValueError("NATIVE_TRAIL_COUNT_LIMIT")
   target=protected_dir(session/group,create=True)
   counts[group]=len(files)
   for file in files:
    if file.is_symlink():raise ValueError("SOURCE_TRAIL_SYMLINK")
    raw=mod["secure_regular_bytes"](file,12000)
    parts=validated_lines(group,file.name,raw,nonce)
    if group in ("trailing_results","trailing_proofs"):
     original_file=source/"trailing_intents"/file.name
     if not original_file.is_file() or original_file.is_symlink():
      raise ValueError("NATIVE_TRAIL_ORIGINAL_INTENT_MISSING")
     intent=validated_lines("trailing_intents",file.name,
                  mod["secure_regular_bytes"](original_file,12000),nonce)
     result=None
     if group=="trailing_proofs":
      result_file=source/"trailing_results"/file.name
      if not result_file.is_file() or result_file.is_symlink():
       raise ValueError("NATIVE_TRAIL_ORIGINAL_RESULT_MISSING")
      result=validated_lines("trailing_results",file.name,
                       mod["secure_regular_bytes"](result_file,12000),nonce)
      linked_consistent("trailing_results",result,intent)
     linked_consistent(group,parts,intent,result)
    action,sha=mod["preserve"](target/file.name,raw)
    if action=="created":created+=1
 return {"schema":"abutron.fp0512.native_trailing_immutable_archive.v1",
         "status":"ARCHIVED_SOURCE_ONLY_BROKER_AMENDMENT_NOT_INDEPENDENTLY_CERTIFIED"
                 if sum(counts.values()) else "NO_NATIVE_TRAILING_RECORDS_YET",
         "checked_at_utc":dt.datetime.now(dt.timezone.utc).isoformat(),
         "account_masked":"••••0512","environment":"DEMO",
         "native_trailing_source_counts":counts,"new_immutable_records":created,
         "native_broker_sltp_amendment_certified":False,
         "native_broker_trailing_readback_certified":False,
         "native_history_and_equity_certified":False,
         "trading_or_crm_changed":False,"broker_orders_sent":0,
         "session_nonce_sha256":hashlib.sha256(nonce.encode()).hexdigest()}

def write_status(out,report):
 protected_dir(out)
 p=out/"trailing-archive-latest.json"
 fd,tmp=tempfile.mkstemp(prefix=".trail-archive-status-",dir=out)
 try:
  with os.fdopen(fd,"w") as f:
   os.fchmod(f.fileno(),0o600)
   json.dump(report,f,sort_keys=True)
   f.write("\n");f.flush();os.fsync(f.fileno())
  os.replace(tmp,p)
 finally:
  if os.path.lexists(tmp):os.unlink(tmp)

def once():
 mod=pinned()
 write_status(OUT,archive_once(mod))

def watch():
 # This daemon only observes already-existing immutable source records.
 # A separate 10-second timer rescans after process restarts or event loss.
 mod=pinned()
 protected_dir(OUT)
 libc=ctypes.CDLL("libc.so.6",use_errno=True)
 fd=libc.inotify_init1(os.O_NONBLOCK|os.O_CLOEXEC)
 if fd<0:raise OSError(ctypes.get_errno(),"inotify init failed")
 wds={};inodes={}
 last_scan=0
 def configure():
  folder=SRC
  if folder.is_symlink() or not folder.is_dir():
   raise ValueError("NATIVE_FP_SOURCE_DIR_UNAVAILABLE")
  for key,p in [("root",folder)]+[(g,folder/g) for g in GROUPS if (folder/g).is_dir()]:
   if p.is_symlink():raise ValueError("NATIVE_TRAIL_WATCH_LINK")
   identity=(p.stat().st_dev,p.stat().st_ino)
   if inodes.get(key)==identity:continue
   wd=libc.inotify_add_watch(fd,os.fsencode(p),
               IN_CREATE|IN_CLOSE_WRITE|IN_MOVED_TO|IN_ONLYDIR)
   if wd<0:raise OSError(ctypes.get_errno(),"native inotify add watch failed")
   wds[wd]=key;inodes[key]=identity
 try:
  while True:
   try:
    configure()
    if time.monotonic()-last_scan>=8:
     write_status(OUT,archive_once(mod))
     last_scan=time.monotonic()
    ready,_,_=select.select([fd],[],[],1.0)
    if ready:
     data=os.read(fd,131072)
     at=0
     changed=False
     while at+EVENT.size<=len(data):
      wd,mask,cookie,length=EVENT.unpack_from(data,at)
      at+=EVENT.size
      name=data[at:at+length].rstrip(b"\x00").decode("utf-8","strict")
      at+=length
      if mask&IN_Q_OVERFLOW:
       write_status(OUT,{"schema":"abutron.fp0512.native_trailing_immutable_archive.v1",
         "status":"INOTIFY_OVERFLOW_UNOBSERVED_INTERVAL_NOT_CERTIFIED",
         "checked_at_utc":dt.datetime.now(dt.timezone.utc).isoformat(),
         "native_broker_sltp_amendment_certified":False})
       changed=True
      elif mask&IN_IGNORED:
       inodes.clear()
      elif (mask&(IN_CLOSE_WRITE|IN_MOVED_TO|IN_CREATE)) and (
             (wds.get(wd)=="root" and name in GROUPS) or
             (wds.get(wd) in GROUPS and NATIVE_NAME.fullmatch(name))):
       changed=True
     if changed:
      configure()
      write_status(OUT,archive_once(mod))
      last_scan=time.monotonic()
   except (OSError,ValueError,UnicodeError,json.JSONDecodeError) as exc:
    write_status(OUT,{"schema":"abutron.fp0512.native_trailing_immutable_archive.v1",
       "status":"TRAILING_ARCHIVE_REQUIRES_REVIEW_"+type(exc).__name__,
       "checked_at_utc":dt.datetime.now(dt.timezone.utc).isoformat(),
       "native_broker_sltp_amendment_certified":False,
       "native_broker_trailing_readback_certified":False})
    time.sleep(2)
 finally:
  os.close(fd)

def selftest():
 nonce="a"*32
 name="123456789.1795000200.txt"
 base=["APEX_FP_NATIVE_TRAIL_INTENT_V1",nonce,"<num>","FPMarketsSC-Demo",
       "123456789","123456789","GER40","SELL","1795000200",
       "25757.5500000000","25700.0000000000","25604.8500000000",
       "1.<num>","10009","1795000300"]
 result=["APEX_FP_NATIVE_TRAIL_RESULT_V1",nonce,"<num>","FPMarketsSC-Demo",
         "123456789","1795000200","1","10009",
         base[9],base[10],base[11],"1795000300"]
 proof=["APEX_FP_BROKER_NATIVE_TRAIL_READBACK_V1",nonce,"<num>",
       "FPMarketsSC-Demo","123456789","1795000200","GER40","SELL",
       base[9],base[10],base[10],base[11],"10009","1795000301",
       "BROKER_SLTP_READBACK_CONFIRMED"]
 for group,parts in (("trailing_intents",base),("trailing_results",result),
                     ("trailing_proofs",proof)):
  assert validated_lines(group,name,("\r\n".join(parts)+"\r\n").encode(),nonce)==parts
 linked_consistent("trailing_results",result,base)
 linked_consistent("trailing_proofs",proof,base,result)
 tested=5
 cases=[
  ("trailing_intents",name,base[:1]+["b"*32]+base[2:]),
  ("trailing_intents",name,base[:10]+["25780.0000000000"]+base[11:]),
  ("trailing_intents",name,base[:-1]),
  ("trailing_results",name,result[:4]+["<num>"]+result[5:]),
  ("trailing_proofs",name,proof[:-1]+["NOT_BROKER_CONFIRMED"]),
  ("trailing_proofs",name,proof[:10]+["25723.000000"]+proof[11:]),
 ]
 for group,filename,parts in cases:
  try:validated_lines(group,filename,("\r\n".join(parts)+"\r\n").encode(),nonce)
  except ValueError:tested+=1
  else:
   if parts==cases[-1][2]:
    try:linked_consistent("trailing_proofs",parts,base,result)
    except ValueError:tested+=1
    else:raise AssertionError("MISMATCHED_ACTUAL_SL_ACCEPTED")
   else:raise AssertionError("BAD_TRAIL_ACCEPTED")
 try:linked_consistent("trailing_proofs",proof,base,None)
 except ValueError:tested+=1
 else:raise AssertionError("ORPHAN_PROOF_ACCEPTED")
 try:linked_consistent("trailing_results",result[:8]+["9"]+result[9:],base)
 except ValueError:tested+=1
 else:raise AssertionError("MUTATED_SLTP_RESULT_ACCEPTED")
 print("NATIVE_TRAILING_ARCHIVE_FOCUSED_TESTS",tested,
       "NO_BROKER_ORDER_OR_PRODUCTION_ARCHIVE_WRITE",True)

def main():
 if sys.argv[1:]==["--selftest"]:selftest()
 elif sys.argv[1:]==["--once"]:once()
 elif sys.argv[1:]==["--watch"]:watch()
 else:raise SystemExit("Usage: --selftest, --once, or --watch")
if __name__=="__main__":main()
