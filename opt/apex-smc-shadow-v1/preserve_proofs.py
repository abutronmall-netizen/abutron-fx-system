#!/usr/bin/python3
"""Preserve existing native broker receipt and position evidence without modifying trades."""
from pathlib import Path
import sqlite3,hashlib,os,re,json,stat
root=Path('/var/lib/apex-native-proof-archive')
root.mkdir(mode=0o700,exist_ok=True)
os.chmod(root,0o700)
copied=0; existing=0;invalid=0
with sqlite3.connect('file:/var/lib/apex-signup/accounts.sqlite3?mode=ro',uri=True,timeout=5) as db:
 ids=[r[0] for r in db.execute("select id from apex_mt5_connections where broker='Deriv' and environment='DEMO' and status='CONNECTED'")]
assert len(ids)<=20
for i,cid in enumerate(ids,1):
 src=Path('/var/lib/private')/('abutron-client-mt5-'+cid)/'terminal/MQL5/Files/ABUTRON'
 dst=root/hashlib.sha256(cid.encode()).hexdigest()[:24]
 dst.mkdir(mode=0o700,exist_ok=True)
 account_new=0
 for category in ['receipts','evidence']:
  folder=src/category
  if not folder.is_dir():continue
  dest=dst/category;dest.mkdir(mode=0o700,exist_ok=True)
  for item in folder.iterdir():
   if not re.fullmatch('[a-f0-9]{64}\\.txt',item.name) or item.is_symlink() or not item.is_file():invalid+=1;continue
   data=item.read_bytes()
   if len(data)<15 or len(data)>5000:invalid+=1;continue
   lines=data.decode('utf-8-sig').splitlines()
   if category=='receipts':
    if len(lines)!=10 or lines[0]!='APEX_NATIVE_V2' or lines[1]!=item.stem:invalid+=1;continue
    basename=item.name
   else:
    if len(lines)!=19 or lines[0]!='APEX_BROKER_POSITION_V2' or lines[1]!=item.stem:invalid+=1;continue
    if lines[16] not in ('OPEN_PROTECTED','OPEN_UNPROTECTED','CLOSED_BROKER_VERIFIED','NOT_YET_VISIBLE'):invalid+=1;continue
    if not re.fullmatch('[0-9]+',lines[18]):invalid+=1;continue
    basename=item.stem+'__'+lines[16]+'__'+lines[18]+'.txt'
   destfile=dest/basename
   if destfile.exists():existing+=1;continue
   fd=os.open(str(destfile),os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
   with os.fdopen(fd,'wb') as f:f.write(data);f.flush();os.fsync(f.fileno())
   assert hashlib.sha256(data).digest()==hashlib.sha256(destfile.read_bytes()).digest()
   copied+=1;account_new+=1
 print('ACCOUNT_INDEX',i,'NEW_PROOF_FILES',account_new)
print('IMMUTABLE_PROOFS_ARCHIVED',copied,'ALREADY_PRESENT',existing,'INVALID_IGNORED',invalid,'ACCOUNTS',len(ids),'ROOT_MODE',oct(root.stat().st_mode&0o777))
