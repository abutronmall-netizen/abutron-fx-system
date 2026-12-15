#!/usr/bin/env python3
from pathlib import Path
from datetime import datetime,timezone
import hashlib,os,stat,shutil,tempfile,json
backup=Path('/var/backups/abutron-trailing-late-bind-20261112T0752Z');backup.mkdir(parents=True,exist_ok=True,mode=0o700)
st=Path('/home/abutron_mt5_ui/.wine-abutron/drive_c/AbutronMT5Demo/MQL5/Experts/ABUTRON_TRAILING_QA_20261112')
rows={
 '6207':('d6fc2524ec373b8d1bc278a8be3ec635','414f8a1952b65a704b7e63403d8428a9afe3368dcaca62e57ef3d23a26cb0571','87d4eed672d6372d8ed33f31b15ffc5d81b05a2a3b8c1be64c73bcb6e46de2e2'),
 '7593':('<num>eee306da891258ad98c654919','c241b3d1f3b75b5717afbd420fc20e18aee80ae3e4ccccbb12e060d7b2b2692c','ba95b6153cce90833d424cc94c3a776e0788af0bd794816ab20a5443deefa644'),
 '9244':('1ead1f08b44dc5ae284eadc9554b1381','f25a239615a78347a36a3840d0966f2cc6b<num>a60d7b8032b0fb91fc739','f33a0822d114a1594a41aa7c458a7c<num>e7b4b6bc5e3c<num>e9da30c')
}
changes={}
hashmap={}
for name,(cid,old,new) in rows.items():
 binary=(st/('DERIV'+name)/('AbutronApexExistingDerivV4_'+name+'.ex5'))
 assert hashlib.sha256(binary.read_bytes()).hexdigest()==new,name
 for release in [Path('/var/lib/private/abutron-client-mt5-'+cid+'/terminal/MQL5/Experts/ABUTRON/AbutronApexExistingDerivV4_'+name+'.ex5'),
                 Path('/usr/local/lib/abutron-6207-v4/AbutronApexExistingDerivV4_'+name+'.ex5') if name=='6207' else Path('/usr/local/lib/abutron-deriv-v4/'+name+'/AbutronApexExistingDerivV4_'+name+'.ex5')]:
  assert release.is_file() and hashlib.sha256(release.read_bytes()).hexdigest()==old,(name,release)
  changes[release]=binary.read_bytes()
 hashmap[old]=new
for root in (Path('/opt/apex-client-mt5'),Path('/usr/local/sbin'),Path('/usr/local/lib/abutron-6207-v4')):
 for p in root.rglob('*'):
  if not p.is_file() or p.is_symlink() or p.stat().st_size>500000:continue
  if p.suffix not in ('.py','.json') and p.parent!=Path('/usr/local/sbin'):continue
  try:raw=p.read_text()
  except (OSError,UnicodeError):continue
  if not any(k in raw for k in hashmap):continue
  for old,new in hashmap.items():raw=raw.replace(old,new)
  if p.suffix=='.py':compile(raw,str(p),'exec')
  if p.suffix=='.json':json.loads(raw)
  changes[p]=raw.encode()
manifest=Path('/usr/local/lib/abutron-6207-v4/release-manifest.json')
d=json.loads(changes[manifest])
src=st/'DERIV6207/AbutronApexExistingDerivV4_6207.mq5'
inc=st/'DERIV6207/AdaptiveRiskProofV2.mqh'
d.update({'source_sha256':hashlib.sha256(src.read_bytes()).hexdigest(),
          'risk_include_sha256':hashlib.sha256(inc.read_bytes()).hexdigest(),
          'compiled_utc':datetime.now(timezone.utc).isoformat()})
changes[manifest]=(json.dumps(d,indent=2,sort_keys=True)+'\n').encode()
changes[Path('/usr/local/lib/abutron-6207-v4/AbutronApexExistingDerivV4_6207.mq5')]=src.read_bytes()
changes[Path('/usr/local/lib/abutron-6207-v4/AdaptiveRiskProofV2.mqh')]=inc.read_bytes()
def atom(p,dat):
 st=p.stat();fd,tmp=tempfile.mkstemp(dir=p.parent,prefix='.trail-')
 try:
  with os.fdopen(fd,'wb') as out:out.write(dat);out.flush();os.fsync(out.fileno())
  os.chmod(tmp,stat.S_IMODE(st.st_mode));os.chown(tmp,st.st_uid,st.st_gid);os.replace(tmp,p)
 finally:
  if os.path.lexists(tmp):os.unlink(tmp)
b={}
for i,p in enumerate(changes):
 assert p.is_file() and not p.is_symlink(),p
 dst=backup/('backup_%03d_'%i+p.name);assert not dst.exists()
 shutil.copy2(p,dst);b[p]=dst
with (backup/'manifest.tsv').open('w') as out:
 for p,dst in b.items():out.write(str(p)+'\t'+str(dst)+'\n')
done=[]
try:
 for p,data in changes.items():
  if p.read_bytes()!=data:atom(p,data);done.append(p)
 assert all(p.read_bytes()==data for p,data in changes.items())
 print('DERIV_REPIN_DEPLOYED',len(done),'files; backups',backup)
except Exception:
 for p in reversed(done):atom(p,b[p].read_bytes())
 raise
