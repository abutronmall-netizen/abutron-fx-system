#!/usr/bin/env python3
"""Transactional ABUTRON V9 Deriv DEMO V50 repair, explicit owner-authorized.
Atomic source swap + DEMO-only opt-in env; no LIVE/CRM/risk/model modifications.
"""
from __future__ import annotations
import datetime,hashlib,json,os,shutil,stat,subprocess,tempfile
from pathlib import Path

STAGE=Path('/tmp/abutron-v50-demo-entry-repair-20261122-v2')
UTC=datetime.timezone.utc
stamp=datetime.datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')
backup=Path('/var/backups')/('abutron-v9-v50-entry-repair-'+stamp)
src=Path('/opt/abutron-v9-demo-risk-20261121/src/abutron')
mapping=[
 (STAGE/'src/abutron/brain/unified.py',src/'brain/unified.py',
  'a58e4fb685a40f2a39f83f672e83fd61cd7b7145f8af29d6ceed<num>c362d'),
 (STAGE/'src/abutron/agent/substrate.py',src/'agent/substrate.py',
  '2d2f<num>ee34d2c45f35c6d3582c503753568cc825eb5d024dd4c1dd16c67'),
 (STAGE/'train_from_trades_causal.py',
  Path('/usr/local/lib/abutron-v9-realtrade-feedback/train_from_trades_causal.py'),
  'c644ff8fd7d4c04da2ebfe02c5f815d4db<num>f5f0e8e2b58788648040aa6'),
 (STAGE/'active_owner_learning.py',Path('/usr/local/sbin/abutron-v9-active-owner-learning'),
  'ba58ccf3ca9346cf3459da38be16df6fb953a062f2073d225d7ce1cd25b315aa')
]
SERVICES=('abutron-v9-production-6207','abutron-v9-deriv-demo-7593',
          'abutron-v9-deriv-demo-9244')
DROP='zzzzz-v50-demo-entry-repair-20261122.conf'
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def run(*args):return subprocess.run(args,check=True,capture_output=True,text=True).stdout.strip()
def atomic_copy(source,dest):
 fd,tmp=tempfile.mkstemp(prefix='.'+dest.name+'.v50.',dir=dest.parent)
 try:
  with os.fdopen(fd,'wb') as f:
   f.write(source.read_bytes());f.flush();os.fsync(f.fileno())
  os.chown(tmp,0,0)
  os.chmod(tmp,stat.S_IMODE(dest.stat().st_mode))
  os.replace(tmp,dest)
 finally:
  if os.path.exists(tmp):os.unlink(tmp)
for stage,target,expected in mapping:
 assert stage.is_file() and target.is_file()
 assert sha(target)==expected,('PRODUCTION_CHANGED_SINCE_REVIEW',target)
 assert stage.stat().st_uid==0,('STAGED_NOT_ROOT',stage)
for name in SERVICES:
 assert (Path('/etc/systemd/system')/(name+'.service.d')).is_dir()
 assert not (Path('/etc/systemd/system')/(name+'.service.d')/DROP).exists()
 assert run('systemctl','show',name+'.service','-p','Environment')
owner_trainer_state=subprocess.run(
 ['systemctl','is-active','abutron-v9-all-owner-causal-candidate-trainer.service'],
 capture_output=True,text=True).stdout.strip()
assert owner_trainer_state!='active','ACTIVE_OWNER_TRAINING_IN_FLIGHT'
backup.mkdir(mode=0o700,parents=True,exist_ok=False)
backupmap=[]
for staged,target,before_sha in mapping:
 dest=backup/target.name
 if dest.exists():dest=backup/(target.parent.name+'_'+target.name)
 shutil.copy2(target,dest)
 dest.chmod(0o600)
 backupmap.append({'target':str(target),'backup':str(dest),'original_sha256':before_sha,
                   'new_sha256':sha(staged)})
for name in SERVICES:
 conf=run('systemctl','cat',name+'.service')
 dest=backup/(name+'.unit.before.txt')
 dest.write_text(conf+'\n');dest.chmod(0o600)
rollback=backup/'rollback.py'
rollback.write_text('''#!/usr/bin/python3
import json,os,subprocess,tempfile,stat
from pathlib import Path
root=Path(__file__).resolve().parent
m=json.loads((root/'manifest.json').read_text())
for f in m['originals']:
 b=Path(f['backup']);t=Path(f['target'])
 fd,tmp=tempfile.mkstemp(prefix='.'+t.name+'.rollback.',dir=t.parent)
 try:
  with os.fdopen(fd,'wb') as o:o.write(b.read_bytes());o.flush();os.fsync(o.fileno())
  os.chown(tmp,0,0);os.chmod(tmp,stat.S_IMODE(t.stat().st_mode));os.replace(tmp,t)
 finally:
  if os.path.exists(tmp):os.unlink(tmp)
for p in m['dropins']:
 path=Path(p)
 if path.is_file():path.unlink()
subprocess.run(['systemctl','daemon-reload'],check=True)
print('V50_DEMO_REPAIR_ROLLED_BACK')
''')
rollback.chmod(0o700)
dropins=[str(Path('/etc/systemd/system')/(name+'.service.d')/DROP) for name in SERVICES]
manifest={'schema':'abutron.v9.v50.demo.entry.repair.rollback.v1',
 'created_utc':datetime.datetime.now(UTC).isoformat(),
 'originals':backupmap,'dropins':dropins,
 'live_accounts_modified':False,'demo_risk_modified':False,
 'production_neural_weights_modified':False,
 'owner_authorized_v50_demo_entry_logic':True}
(backup/'manifest.json').write_text(json.dumps(manifest,indent=2,sort_keys=True)+'\n')
(backup/'manifest.json').chmod(0o600)
applied=[]
try:
 for staged,target,_ in mapping:
  atomic_copy(staged,target)
  applied.append(str(target))
 for path in dropins:
  p=Path(path)
  p.write_text('[Service]\nEnvironment=ABUTRON_V50_DEMO_ENTRY_REPAIR=1\n')
  os.chown(p,0,0);p.chmod(0o644)
  applied.append(str(p))
 run('systemctl','daemon-reload')
 envs={}
 for name in SERVICES:
  environment=run('systemctl','show',name+'.service','-p','Environment')
  assert 'ABUTRON_V50_DEMO_ENTRY_REPAIR=1' in environment
  assert 'ABUTRON_DERIV_PER_TRADE_PCT=0.20' in environment
  assert 'ABUTRON_PORTFOLIO_CAP_PCT=0.30' in environment
  assert 'ABUTRON_LIVE_TRADING_ENABLED=false' in environment
  envs[name]=True
 result={'status':'V50_DEMO_ENTRY_REPAIR_INSTALLED','verified_utc':datetime.datetime.now(UTC).isoformat(),
  'backup':str(backup),'new_sources_sha256':{str(t):sha(t) for _,t,_ in mapping},
  'demo_services_enabled':envs,'live_modified':False,'broker_orders_submitted':0,
  'risk_changed':False,'neural_model_weights_modified':False}
 print(json.dumps(result,sort_keys=True))
except Exception:
 if applied:
  subprocess.run(['/usr/bin/python3',str(rollback)],check=True)
 raise
