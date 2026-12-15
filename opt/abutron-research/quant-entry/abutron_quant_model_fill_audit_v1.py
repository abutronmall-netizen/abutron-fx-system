#!/usr/bin/env python3
"""ABUTRON immutable model-to-broker receipt evidence archiver, Deriv 6207 DEMO.
Reads signed-session MT5 native audit records + durable order ledger + frozen
quant model provenance. Never executes orders. No simulated fills permitted.
"""
from __future__ import annotations
import datetime as dt,hashlib,importlib.util,json,math,os,re,sqlite3,stat,statistics,tempfile
from pathlib import Path

ROOT=Path('/var/lib/abutron-quant-first/rdagent-qwen-discovery')
PROVENANCE=ROOT/'dispatch-model-provenance'
STORE=ROOT/'verified-native-model-fills.sqlite3'
REPORT=ROOT/'model-broker-fill-attribution-latest.json'
OUTPUT=ROOT/'broker-verified-model-fills'
LEDGER=Path('/var/lib/apex-client-feed/execution-ledger.sqlite3')
BASE=ROOT/'frozen-cohort-v1.json'
EXPR=ROOT/'expression-frozen-cohort-v1.json'
AUDIT_CODE=Path('/opt/apex-client-mt5/quant-first/abutron_prospective_execution_audit_v2.py')
CID='d6fc2524ec373b8d1bc278a8be3ec635'
HEX64=re.compile('^[a-f0-9]{64}$')
SCHEMA='abutron.quant.broker_verified_model_fills.v1'
MIN_MODEL_FILLS=30

def clock():return dt.datetime.now(dt.timezone.utc)
def read(p,maxsize=100000,owner_root=False):
 st=p.lstat()
 if not stat.S_ISREG(st.st_mode) or not 1<=st.st_size<=maxsize or (
    owner_root and (st.st_uid!=0 or stat.S_IMODE(st.st_mode)&0o077)):
  raise ValueError('NOT_AUTHENTIC_ROOT_PRIVATE_SOURCE')
 return json.loads(p.read_text())
def sha(path):return hashlib.file_digest(path.open('rb'),'sha256').hexdigest()
def atomic(p,data):
 p.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
 if p.is_symlink():raise ValueError('OUTPUT_SYMLINK')
 fd,tmp=tempfile.mkstemp(prefix='.model-broker-attribution-',dir=p.parent)
 try:
  with os.fdopen(fd,'w') as f:
   json.dump(data,f,sort_keys=True,indent=2,allow_nan=False);f.write('\n');f.flush();os.fsync(f.fileno())
  os.chmod(tmp,0o600);os.replace(tmp,p)
 finally:
  if os.path.exists(tmp):os.unlink(tmp)
def load_native():
 s=importlib.util.spec_from_file_location('authenticated_existing_broker_audit',str(AUDIT_CODE))
 m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
 t,login,state=m.account()
 if state!='CONNECTED':raise ValueError('DERIV_ACCOUNT_NOT_CONNECTED')
 files=t/'Files'
 ready,reason,nonce=m.ea_status(files,t,login)
 if not ready:raise ValueError('EA_BROKER_AUDIT_NOT_READY_'+reason)
 return m,files,nonce,login
def models():
 permitted={}
 for p,kind in ((BASE,'BASE'),(EXPR,'QWEN_COMPOSED')):
  j=read(p,500000)
  if kind=='BASE' and j.get('schema')!='abutron.quant.immutable_bounded_factor_cohort.v1':
   raise ValueError('BASE_FROZEN_COHORT_UNTRUSTED')
  if kind=='QWEN_COMPOSED' and j.get('schema')!='abutron.rdq.immutable_expression_cohort.v1':
   raise ValueError('EXPRESSION_FROZEN_COHORT_UNTRUSTED')
  digest=sha(p)
  for sym,factors in j['models'].items():
   for factor,z in factors.items():
    version=z.get('model_version')
    if not isinstance(version,str) or not HEX64.fullmatch(version):
     raise ValueError('MODEL_UNVERSIONED')
    permitted[(sym,factor,version)]={'cohort_sha256':digest,'kind':kind}
 return permitted
def setup(db):
 db.execute('PRAGMA journal_mode=WAL');db.execute('PRAGMA synchronous=FULL')
 db.executescript("""CREATE TABLE IF NOT EXISTS verified_fills(
  signal_key TEXT PRIMARY KEY, model_version TEXT NOT NULL, model_factor TEXT NOT NULL,
  source_cohort_sha256 TEXT NOT NULL, symbol TEXT NOT NULL,side TEXT NOT NULL,
  broker_order INTEGER NOT NULL, broker_deal INTEGER NOT NULL UNIQUE,
  broker_position INTEGER NOT NULL, created_at_utc TEXT NOT NULL,
  captured_at_utc TEXT NOT NULL, native_evidence_sha256 TEXT NOT NULL,
  requested_price REAL NOT NULL, broker_fill_price REAL NOT NULL,
  adverse_slippage_bps REAL NOT NULL,quote_spread_bps REAL NOT NULL,
  entry_commission_usd REAL NOT NULL,entry_fee_usd REAL NOT NULL,
  entry_swap_usd REAL NOT NULL, protected INTEGER NOT NULL CHECK(protected=1)
 ) WITHOUT ROWID;
 CREATE INDEX IF NOT EXISTS model_receipt_version ON verified_fills(model_version,symbol);""")
def validate_one(native,files,nonce,login,raw,allowed,ledger):
 key=raw['signal_key']
 if not isinstance(key,str) or not HEX64.fullmatch(key):raise ValueError('MODEL_PROVENANCE_KEY_INVALID')
 if (raw.get('schema')!='abutron.quant.demo_order_model_provenance.v1'
     or raw.get('broker')!='Deriv' or raw.get('environment')!='DEMO'
     or raw.get('account_suffix')!='6207'
     or raw.get('orders_acknowledged')!=0):
  raise ValueError('MODEL_PROVENANCE_ACCOUNT_OR_ORDER_CLAIM_INVALID')
 sym,side,factor,version=raw.get('symbol'),raw.get('side'),raw.get('model_factor'),raw.get('model_version')
 if (sym, factor, version) not in allowed or allowed[(sym,factor,version)]['cohort_sha256']!=raw.get('model_cohort_sha256'):
  raise ValueError('MODEL_PROVENANCE_FROZEN_COHORT_MISMATCH')
 if sym not in native.SYMS or side not in ('BUY','SELL'):
  raise ValueError('NATIVE_AUDITOR_SYMBOL_NOT_CERTIFIED')
 r=ledger.execute("""SELECT symbol,side,state,broker_order,broker_deal,broker_position
   FROM attempts WHERE connection_id=? AND signal_key=? AND broker='Deriv' AND environment='DEMO'
   AND broker_server='Deriv-Demo'""",(CID,key)).fetchall()
 if len(r)!=1:raise ValueError('MODEL_ORDER_NOT_UNIQUELY_IN_NATIVE_LEDGER')
 a,b,state,order,deal,position=r[0]
 if (a!=sym or b!=side or state not in ('OPEN_PROTECTED','CLOSED_RECONCILED')
   or any(type(z)!=int or z<=0 for z in (order,deal,position))):
  raise ValueError('MODEL_BROKER_POSITION_NOT_ACKNOWLEDGED_AND_PROTECTED')
 audit=files/'ABUTRON/execution-audit'
 paths={suffix:audit/(key+suffix) for suffix in native.FIELDS}
 event=native.validate_capture(paths,nonce,login)
 if event.get('position_protected') is not True or event.get('signal_key_prefix')!=key[:12] or event.get('symbol')!=sym or event.get('side')!=side:
  raise ValueError('MODEL_NATIVE_REQUEST_TO_PROTECTED_FILL_NOT_VERIFIED')
 p=native.readlines(paths['.protected.txt'],native.FIELDS['.protected.txt'][0],native.FIELDS['.protected.txt'][1])
 q=native.readlines(paths['.request.txt'],native.FIELDS['.request.txt'][0],native.FIELDS['.request.txt'][1])
 if (int(p[7]),int(p[8]),int(p[9]))!=(order,deal,position):
  raise ValueError('NATIVE_FILL_IDENTIFIERS_DO_NOT_MATCH_LEDGER')
 if not isinstance(raw.get('entry_m5'),int) or not raw['entry_m5']%300==0:
  raise ValueError('INVALID_CAUSAL_MODEL_ENTRY_TIME')
 if 'first_observed_utc' not in raw:raise ValueError('MISSING_GENUINE_FORWARD_OBSERVATION_TIME')
 first=dt.datetime.fromisoformat(str(raw['first_observed_utc']).replace('Z','+00:00'))
 if first.tzinfo is None:raise ValueError('MODEL_SOURCE_TIME_NAIVE')
 if not first.timestamp()<raw['entry_m5']:
  raise ValueError('MODEL_SIGNAL_BACKFILLED_AFTER_ORDER')
 costs=('adverse_slippage_bps','quote_spread_bps_at_request','entry_commission_usd','entry_fee_usd','entry_swap_usd')
 if not all(isinstance(event[x],(float,int)) and math.isfinite(event[x]) for x in costs):
  raise ValueError('NATIVE_BROKER_COST_SAMPLES_INVALID')
 hashes=[]
 for suffix in sorted(native.FIELDS):
  path=paths[suffix]
  if path.is_symlink() or path.stat().st_size>12000:raise ValueError('NATIVE_CAPTURE_UNTRUSTED')
  hashes.append(sha(path))
 digest=hashlib.sha256(json.dumps(hashes,sort_keys=True,separators=(',',':')).encode()).hexdigest()
 return (key,version,factor,raw['model_cohort_sha256'],sym,side,
    order,deal,position,str(raw['created_at_utc']),clock().isoformat(),digest,
    event['actual_native_requested_price'],event['actual_broker_fill_price'],
    event['adverse_slippage_bps'],event['quote_spread_bps_at_request'],
    event['entry_commission_usd'],event['entry_fee_usd'],event['entry_swap_usd'],1)

def derive(db,allowed):
 eligible={}
 for (sym,factor,version),cohort in allowed.items():
  rows=db.execute("""SELECT signal_key,broker_deal,native_evidence_sha256,adverse_slippage_bps,
       quote_spread_bps,entry_commission_usd,entry_fee_usd,entry_swap_usd
       FROM verified_fills WHERE model_version=? AND symbol=? AND model_factor=?
       ORDER BY signal_key""",(version,sym,factor)).fetchall()
  if len(rows)<MIN_MODEL_FILLS:continue
  if any(not all(math.isfinite(x) for x in r[3:]) for r in rows):
   raise ValueError('INVALID_ARCHIVED_BROKER_FEES')
  adverse=sorted(max(0.,x[3]) for x in rows)
  p95=adverse[math.ceil(.95*len(adverse))-1]
  parts=[(x[0],x[1],x[2]) for x in rows]
  sig=hashlib.sha256(json.dumps(parts,separators=(',',':')).encode()).hexdigest()
  proof={'schema':SCHEMA,'broker':'Deriv','environment':'DEMO',
    'account_suffix':'6207','model_version':version,'symbol':sym,
    'model_factor':factor,'cohort_digest':cohort['cohort_sha256'],
    'verification_method':'INDEPENDENT_NATIVE_BROKER_RECEIPT_RECONCILIATION',
    'actual_client_requested_price_and_fill_linked':True,
    'all_positions_protected':True,'actual_commission_and_spread_verified':True,
    'native_request_receipt_source_sha256':sig,
    'model_linked_protected_receipt_count':len(rows),
    'adverse_slippage_p95_bps':round(p95,7),
    'checked_at_utc':clock().isoformat(),
    'not_full_broker_tick_spread_distribution':True}
  atomic(OUTPUT/(version+'.json'),proof)
  eligible[version]={'broker_protected_fills':len(rows),'adverse_p95_bps':round(p95,5),
      'cost_proof_sha256':sig,'native_receipt_verified':True}
 return eligible

def main():
 ROOT.mkdir(parents=True,exist_ok=True,mode=0o750)
 import fcntl
 with (ROOT/'model-fill-audit.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  native,files,nonce,login=load_native()
  allowed=models()
  if PROVENANCE.is_symlink():raise ValueError('PROVENANCE_DIRECTORY_UNTRUSTED')
  created=0;bad=[]
  db=sqlite3.connect(STORE,timeout=5)
  try:
   db.execute('PRAGMA busy_timeout=5000');setup(db)
   with sqlite3.connect('file:'+str(LEDGER)+'?mode=ro',uri=True,timeout=6) as con:
    con.execute('PRAGMA query_only=ON')
    for path in sorted(PROVENANCE.glob('*.json'))[-500:] if PROVENANCE.exists() else []:
     try:
      if not HEX64.fullmatch(path.stem):raise ValueError('PROVENANCE_FILENAME_INVALID')
      source=read(path,12000,owner_root=True)
      if source.get('signal_key')!=path.stem:raise ValueError('FILE_KEY_MISMATCH')
      row=validate_one(native,files,nonce,login,source,allowed,con)
      old=db.execute('select broker_deal,native_evidence_sha256 from verified_fills where signal_key=?',(row[0],)).fetchone()
      if old is not None:
       if old!=(row[7],row[11]):raise ValueError('ARCHIVED_IMMUTABLE_MODEL_FILL_CONFLICT')
       continue
      db.execute("""INSERT INTO verified_fills VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",row)
      created+=1
     except (OSError,ValueError,KeyError,TypeError,sqlite3.Error) as e:
      bad.append({'key_prefix':path.stem[:12],'error':str(e)[:100]})
   db.commit()
   eligible=derive(db,allowed)
   count=db.execute('select count(*) from verified_fills').fetchone()[0]
  finally:db.close()
  atomic(REPORT,{'schema':'abutron.quant.native_model_fill_attribution.v1',
      'checked_at_utc':clock().isoformat(),'native_audit_broker_session_verified':True,
      'model_provenance_files_scanned':len(list(PROVENANCE.glob('*.json'))) if PROVENANCE.exists() else 0,
      'new_verified_native_broker_fills':created,
      'total_archived_model_broker_fills':count,
      'models_with_30_or_more_verified_fills':eligible,
      'rejected_or_unresolved_proof_count':len(bad),
      'latest_rejections':bad[-10:],
      'broker_order_requests_sent':0,
      'model_order_authorizations_issued':0,
      'environment':'DEMO'})
  print('QUANT_BROKER_RECEIPT_ATTRIBUTION','archived',count,'new',created,'eligible_fill_evidence_models',len(eligible),'orders',0)

if __name__=='__main__':main()
