import os,sys,subprocess
from pathlib import Path
a=sys.argv[1]
assert a in ('6207','7593','9244')
unit=f'abutron-pr37-direct-writer-demo{a}-qa.service'
cg=subprocess.check_output(['systemctl','show',unit,'-p','ControlGroup','--value'],text=True).strip()
pids=(Path('/sys/fs/cgroup')/cg.lstrip('/')/'cgroup.procs').read_text().split()
state='/var/lib/private/abutron-pr37-direct-writer-demo'+a+'-qa'
terminal='Z:'+state.replace('/','\\')+'\\terminal\\terminal64.exe'
ps=[Path('/proc')/p for p in pids if (Path('/proc')/p/'cmdline').read_bytes().split(b'\x00')[0].decode(errors='ignore').lower()==terminal.lower()]
if len(ps)!=1:raise RuntimeError('need exactly one running terminal')
p=ps[0]
import sqlite3
with sqlite3.connect('file:/var/lib/apex-signup/accounts.sqlite3?mode=ro',uri=True) as db:
 rows=db.execute("select account_reference,id from apex_mt5_connections where broker='Deriv' and broker_server='Deriv-Demo' and environment='DEMO' and status='CONNECTED' and account_reference like ?",('%'+a,)).fetchall()
assert len(rows)==1
db_cid=rows[0][1]
items=dict(v.split(b'=',1) for v in (p/'environ').read_bytes().split(b'\x00') if b'=' in v)
env={k:items[k.encode()].decode() for k in ('WINEPREFIX','HOME','DISPLAY','XAUTHORITY')}
env.update(PATH='/usr/bin:/bin',WINEDEBUG='-all',WINEARCH='win64',PYTHONDONTWRITEBYTECODE='1')
identity=(p/'status').read_text()
uid=identity.split('Uid:')[1].split()[0];gid=identity.split('Gid:')[1].split()[0]
root='/opt/abutron/deriv-v9-market-observer/'
cmd=['nsenter','-t',p.name,'-m','--','setpriv','--reuid='+uid,'--regid='+gid,'--clear-groups','--no-new-privs','/opt/abutron/apex-wine-source/bin/wine',root+'python311/python.exe','-B','Z:'+root.replace('/','\\')+'probe.py',terminal,str(rows[0][0])]

import json, time, tempfile
root_data=Path('/var/lib/abutron-v9-production-'+a)
with sqlite3.connect('file:'+str(root_data/'engine.db')+'?mode=ro',uri=True) as db:
 db.row_factory=sqlite3.Row
 row=db.execute("select symbol,direction,volume,price,stop_loss,take_profit from candidates where reason_code='BROKER_NATIVE_ORDERCHECK_FAILED' order by rowid desc limit 1").fetchone()
 if row and "--diagnose" in sys.argv:
  request=dict(row)
  files=Path(state)/'terminal/MQL5/Files'
  receipts=sorted(files.glob('ABUTRON_NATIVE_RECEIPTS_V2_*.txt'),key=lambda f:f.stat().st_mtime,reverse=True)
  for f in receipts[:8]:
   try:receipt=json.loads(f.read_bytes())
   except (ValueError,OSError):continue
   if receipt.get('reason')=='BROKER_NATIVE_ORDERCHECK_FAILED' and abs(receipt['sl']-request['stop_loss'])<0.000005 and abs(receipt['tp']-request['take_profit'])<0.000005:
    request['receipt_time']=f.stat().st_mtime
    break
  cmd.append(json.dumps(request,separators=(',',':')))
run=subprocess.run(cmd,env=env,cwd='/',timeout=55,check=True,stdout=subprocess.PIPE)
out=json.loads(run.stdout)
if out['login']!=int(rows[0][0]) or out['server']!='Deriv-Demo' or not out['connected'] or abs(time.time()-out['sample_epoch'])>10:
 raise ValueError('STALE_OR_MISMATCHED_NATIVE_ACCOUNT')
out['connection_id']=db_cid
fd,tmp=tempfile.mkstemp(dir=root_data,prefix='.native-market-')
try:
 with os.fdopen(fd,'w') as f:json.dump(out,f,allow_nan=False,separators=(',',':'))
 os.replace(tmp,root_data/'deriv-native-market.json')
finally:
 if os.path.exists(tmp):os.unlink(tmp)
print(a,'symbol_count',len(out['instruments']),'missing',out['errors'],'no_send_checks',out.get('stored_stops_at_current_quote'),out.get('same_distances_at_current_quote'))
