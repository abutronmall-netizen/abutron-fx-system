#!/usr/bin/env python3
"""ABUTRON 6207 quantitative DEMO cutover V3.
Dedicated new authorization, not replay of a consumed one-shot. Real risk, broker,
customer and model checks are repeated before each effective-control acknowledgment.
No order IO here. Operator policy allows DEMO only, never LIVE or other account.
"""
from __future__ import annotations
import argparse,datetime as dt,fcntl,hashlib,json,math,os,sqlite3,stat,sys,tempfile,time
from pathlib import Path
sys.path[:0]=['/opt/apex-client-mt5','/opt/apex-client-mt5/quant-first',
              '/opt/apex-client-mt5/execution-fix','/opt/apex-client-portal','/opt/apex-signup']
import apex_native_order_runtime as native
import apex_signal_native_router_v1 as router
import customer_order_ledger as ledger
from apex_portfolio_guard_v3 import capacity,UnsafeExposure
from activation_ack import is_entitled

CID='d6fc2524ec373b8d1bc278a8be3ec635'
ROOT=Path('/var/lib/abutron-6207-pilot')
APPROVAL=Path('/etc/abutron/6207-quant-demo-v3-approval.json')
SOURCE=ROOT/'source-retirement-owner-confirmation-v1.json'
RESEARCH=Path('/var/lib/abutron-quant-first/rdagent-qwen-discovery')
GATE=RESEARCH/'promotion-latest.json'
BRIDGE=RESEARCH/'native-bridge-latest.json'
FORWARD=RESEARCH/'forward-latest.json'
MARKET=Path('/var/lib/apex/operator-live/native-market.json')
POLICY=Path('/etc/abutron/optionc-live-010.json')
REPORT=ROOT/'quant-demo-cutover-v3.json'
DB=Path('/var/lib/apex-signup/accounts.sqlite3')
MAX_AGE=390
class Denied(RuntimeError):pass

def utc():return dt.datetime.now(dt.timezone.utc)
def seconds(s):
 t=dt.datetime.fromisoformat(str(s).replace('Z','+00:00'))
 if t.tzinfo is None:raise Denied('NAIVE_EVIDENCE_TIMESTAMP')
 return t.timestamp()
def read(p,limit=<num>,private=False):
 if p.is_symlink() or not p.is_file():raise Denied('SOURCE_MISSING_'+p.name)
 st=p.stat()
 if not 0<st.st_size<=limit or (private and (st.st_uid!=0 or stat.S_IMODE(st.st_mode)&0o077)):
  raise Denied('SOURCE_PRIVACY_OR_SIZE_INVALID_'+p.name)
 return json.loads(p.read_text())
def fresh(p,expected,age=180):
 x=read(p)
 if x.get('schema')!=expected:raise Denied('SOURCE_SCHEMA_INVALID_'+p.name)
 timestamp=x.get('checked_at_utc',x.get('generated_at_utc'))
 diff=time.time()-seconds(timestamp)
 if not -15<=diff<=age:raise Denied('SOURCE_TIMESTAMP_STALE_'+p.name)
 return x
def eligible_model():
 g=fresh(GATE,'abutron.factor_discovery.mandatory_promotion_gate.v2',MAX_AGE)
 b=fresh(BRIDGE,'abutron.quant.native_bridge.readonly.v1',120)
 f=fresh(FORWARD,'abutron.factor_discovery.causal_forward.v1',130)
 if b.get('source_cohort_hashes')!=g.get('model_cohorts_sha256'):
  raise Denied('IMMUTABLE_QUANT_COHORT_HASHES_DO_NOT_MATCH')
 if (g.get('demo_risk_policy_verified') is not True or
     b.get('account_suffix')!='6207' or b.get('environment')!='DEMO' or
     b.get('broker')!='Deriv' or
     g.get('research_candidate_models')!=b.get('frozen_models') or
     f.get('model_count')!=g.get('research_candidate_models') or
     g.get('production_trading_enabled_by_gate') is not False or
     b.get('automatic_order_submission_authorized_by_this_bridge') is not False):
  raise Denied('QUANT_EVIDENCE_OR_BROKER_SCOPE_MISMATCH')
 if g.get('pilot_research_eligible_count',0)<1 and g.get('auto_demo_model_evidence_approved_count',0)<1:
  raise Denied('NO_INDEPENDENT_POSITIVE_EDGE_MODELS')
 return g,b,f
def operator():
 a=read(APPROVAL,4096,private=True)
 if (a.get('schema')!='abutron.quant.6207.demo_autopilot_operator_approval.v3' or
     a.get('authorized') is not True or a.get('account_suffix')!='6207' or
     a.get('broker')!='Deriv' or a.get('environment')!='DEMO' or
     a.get('demo_only') is not True or a.get('allow_live') is not False or
     a.get('per_trade_risk_pct')!=0.1 or a.get('portfolio_ceiling_pct')!=20 or
     a.get('max_broker_pilot_orders_per_day')!=3 or
     a.get('external_provider_source_deletion_verified') is not False or
     a.get('owner_accepted_source_provider_not_verified_for_demo') is not True or
     a.get('previous_one_shot_consumed') is not True):
  raise Denied('SCOPED_OPERATOR_APPROVAL_INVALID')
 now=time.time()
 if not seconds(a['valid_from_utc'])<=now<seconds(a['expires_at_utc']):
  raise Denied('SCOPED_OPERATOR_APPROVAL_EXPIRED')
 if seconds(a['expires_at_utc'])-seconds(a['valid_from_utc'])>32*86400:
  raise Denied('SCOPED_OPERATOR_WINDOW_TOO_LONG')
 if not (ROOT/'ONE_SHOT_CONSUMED').is_file():
  raise Denied('PREVIOUS_ONE_SHOT_MARKER_ABSENT')
 source=read(SOURCE,4096,private=True)
 if (source.get('schema')!='abutron.6207.owner_attested_source_retirement.v1' or
     source.get('provider_api_verified') is not False or
     source.get('status')!='OWNER_CONFIRMED_DELETED' or
     source.get('account_suffix')!='6207'):
  raise Denied('SOURCE_OWNERSHIP_ATTESTATION_INVALID')
 for unit in ('abutron-apex-native-orders.timer','abutron-6207-multi-trial-dispatch.timer',
              'abutron-6207-one-shot-dispatch.timer'):
  import subprocess
  state=subprocess.run(['systemctl','is-active','--quiet',unit],timeout=2)
  if state.returncode==0:raise Denied('CONFLICTING_ORDER_WRITER_TIMER_ACTIVE')
 return a
def account():
 p=read(POLICY,50000)
 if (p.get('schema')!='abutron.optionc.activation.v2' or
     p.get('demo_only') is not True or p.get('deriv_enabled') is not True or
     p.get('portfolio_ceiling_pct')!=20 or p.get('risk_budget_pct_per_trade')!=0.1 or
     p.get('deriv_connection_allowlist')!=[CID]):
  raise Denied('SCOPE_OR_RISK_POLICY_UNVERIFIED')
 if not router.manager.attest(CID,'Deriv','Deriv-Demo'):
  raise Denied('DERIV_SESSION_UNATTESTED')
 with sqlite3.connect('file:'+str(DB)+'?mode=ro',uri=True,timeout=8) as con:
  con.execute('PRAGMA query_only=ON')
  row=con.execute("""SELECT x.id,x.account_id,x.broker,x.environment,x.broker_server,x.status,
            x.worker_binding,x.account_reference,COALESCE(t.desired_enabled,0),
            COALESCE(t.effective_enabled,0),x.broker_verified_at
        FROM apex_mt5_connections x JOIN apex_trade_controls t ON t.connection_id=x.id
        WHERE x.id=?""",(CID,)).fetchone()
  if (row is None or row[0]!=CID or row[2:6]!=('Deriv','DEMO','Deriv-Demo','CONNECTED') or
      row[6]!='abutron-client-mt5-'+CID or not str(row[7]).endswith('6207') or
      row[8]!=1 or row[10] is None):
   raise Denied('DERIV_6207_DESIRED_OR_BROKER_IDENTITY_INVALID')
  other=con.execute("""SELECT COUNT(*) FROM apex_trade_controls t JOIN apex_mt5_connections x
       ON x.id=t.connection_id WHERE x.broker='Deriv' AND x.id!=?
       AND t.effective_enabled=1""",(CID,)).fetchone()[0]
  if other:raise Denied('OTHER_DERIV_EFFECTIVE_ON')
  entrow=(row[2],row[3],row[7],row[4],row[5],row[10],row[6])
  if not is_entitled(con,row[1],CID,entrow):
   raise Denied('CUSTOMER_LICENSE_OR_TRIAL_NOT_ENTITLED')
 ea,error=native.ea_state_v2(CID,row[7],row[4])
 if (error or not ea or ea.get('protocol_version')!=3 or
     not ea.get('native_demo_orders_enabled') or
     not ea.get('account_trade_allowed') or not ea.get('terminal_trade_allowed') or
     ea.get('pending_orders')!=0):
  raise Denied('MT5_NATIVE_EA_V3_NOT_READY')
 native.verify_6207_audit_readiness(ea['files'],ea['nonce'],row[7],row[4])
 data=native.fresh_customer_broker_feed(CID,row[1])
 try:occupied=capacity(CID,data,ea,row[7],row[4],ledger.SYMBOLS,ledger.DB)
 except UnsafeExposure as e:raise Denied('PORTFOLIO_BROKER_LEDGER_PROOF_'+str(e)[:90]) from e
 if len(occupied)>=13 or not isinstance(data.get('equity_usd'),(int,float)) or data['equity_usd']<=0:
  raise Denied('BROKER_PORTFOLIO_CAPACITY_OR_EQUITY_INVALID')
 risks=[]
 with sqlite3.connect('file:'+str(ledger.DB)+'?mode=ro',uri=True,timeout=6) as con:
  con.execute('PRAGMA query_only=ON')
  riskrows=con.execute("""SELECT buffered_loss_usd FROM attempts WHERE connection_id=?
      AND state='OPEN_PROTECTED'""",(CID,)).fetchall()
  if any(x[0] is None or not math.isfinite(float(x[0])) or float(x[0])<0 for x in riskrows):
   raise Denied('NATIVE_BROKER_RISK_UNVERIFIED')
  risks=[float(x[0]) for x in riskrows]
 if sum(risks)+.001*data['equity_usd']>.20*data['equity_usd']:
  raise Denied('PORTFOLIO_RISK_CEILING_REACHED')
 return row,ea,data,occupied

def inspect():
 status={'schema':'abutron.quant.6207.demo_cutover.v3','checked_at_utc':utc().isoformat(),
   'status':'WAITING_FOR_INDEPENDENT_QUANT_MODEL_PROOF','reason':'UNVERIFIED',
   'broker':'Deriv','environment':'DEMO','account_suffix':'6207','source_provider_verified':False,
   'previous_one_shot_reused':False,'orders_sent':0,'effective_switch_modified_by_inspection':False}
 try:
  operator()
  row,ea,broker,occupied=account()
  status.update({'current_positions':len(occupied),'occupied_symbols':sorted(occupied),
    'broker_equity_usd':broker['equity_usd'],'native_v3_ready':True,
    'customer_desired_enabled':bool(row[8]),'customer_effective_enabled':bool(row[9])})
  g,b,f=eligible_model()
  status.update({'status':'READY_FOR_FRESH_QUANT_DEMO_ACTIVATION','reason':'NONE',
                'qualified_pilot_models':g['pilot_research_eligible_count'],
                'qualified_automatic_models':g['auto_demo_model_evidence_approved_count'],
                'model_count':f['model_count']})
 except (Denied,OSError,ValueError,sqlite3.Error,KeyError,TypeError,RuntimeError) as exc:
  status['reason']=str(exc)[:145]
 ROOT.mkdir(parents=True,exist_ok=True,mode=0o700)
 if REPORT.is_symlink():raise Denied('REPORT_SYMLINK')
 fd,temp=tempfile.mkstemp(prefix='.quant-cutover-',dir=ROOT)
 try:
  with os.fdopen(fd,'w') as out:
   json.dump(status,out,sort_keys=True,indent=2,allow_nan=False);out.write('\n');out.flush();os.fsync(out.fileno())
  os.chmod(temp,0o600);os.replace(temp,REPORT)
 finally:
  if os.path.exists(temp):os.unlink(temp)
 print('DERIV_QUANT_DEMO_CUTOVER',status['status'],status['reason'],'ORDERS',0)
 return status
def delegation_active(cid,owner,desired,now=None):
 """Only the fresh V3 scoped operator ACK may own Deriv DEMO 6207 effective state."""
 if cid!=CID or desired!=1:return False
 now=time.time() if now is None else float(now)
 try:
  report=read(REPORT,30000,private=True)
  if (report.get('schema')!='abutron.quant.6207.demo_cutover.v3' or
      report.get('status')!='READY_FOR_FRESH_QUANT_DEMO_ACTIVATION' or
      not -2<=now-seconds(report.get('checked_at_utc'))<=12):
   return False
  operator()
  row,ea,broker,occupied=account()
  if row[1]!=owner or row[8]!=1:return False
  eligible_model()
  return True
 except (Denied,OSError,ValueError,KeyError,TypeError,sqlite3.Error,RuntimeError):
  return False

def acknowledge():
 if os.geteuid()!=0:raise Denied('ROOT_REQUIRED')
 status=inspect()
 # Never enable effective trading based on a stale one-time preflight.
 enabled=status['status']=='READY_FOR_FRESH_QUANT_DEMO_ACTIVATION'
 if enabled:
  try: operator();account();eligible_model()
  except Exception:enabled=False
 with sqlite3.connect(str(DB),timeout=10,isolation_level=None) as c:
  c.execute('PRAGMA busy_timeout=10000');c.execute('BEGIN IMMEDIATE')
  try:
   row=c.execute("""SELECT x.account_id,x.broker,x.environment,x.broker_server,x.status,
       t.desired_enabled,t.effective_enabled FROM apex_mt5_connections x
       JOIN apex_trade_controls t ON t.connection_id=x.id WHERE x.id=?""",(CID,)).fetchone()
   if not row:raise Denied('ACCOUNT_DELETED_DURING_ACK')
   owner,broker,env,server,connected,desired,effective=row
   allow=bool(enabled and desired==1 and (broker,env,server,connected)==
             ('Deriv','DEMO','Deriv-Demo','CONNECTED'))
   if effective!=int(allow):
    timestamp=int(time.time())
    update=c.execute("""UPDATE apex_trade_controls SET effective_enabled=?,
       updated_at=?,last_error=? WHERE connection_id=? AND desired_enabled=?
       AND effective_enabled=?""",(int(allow),timestamp,None if allow else 'QUANT_6207_'+status['reason'][:90],
       CID,desired,effective))
    if update.rowcount!=1:raise Denied('CUTOVER_CONCURRENT_CHANGE')
    c.execute("""INSERT INTO apex_trade_control_audit
         (account_id,connection_id,requested_enabled,outcome,occurred_at)
         VALUES(?,?,?,?,?)""",(owner,CID,desired,
      '6207_QUANT_DEMO_EVIDENCE_READY_NO_ORDER' if allow else
      '6207_QUANT_MODEL_GATE_WAIT_NO_ORDER',timestamp))
   c.execute('COMMIT')
  except Exception:
   c.execute('ROLLBACK');raise
 print('DERIV_QUANT_DEMO_ACK','EFFECTIVE',int(allow),'MODEL_GATE',
       'READY' if enabled else status['reason'],'ORDERS',0)
 return allow
def main():
 p=argparse.ArgumentParser()
 mode=p.add_mutually_exclusive_group(required=True)
 mode.add_argument('--inspect',action='store_true');mode.add_argument('--ack',action='store_true')
 args=p.parse_args()
 if args.inspect:inspect()
 else:acknowledge()
if __name__=='__main__':main()
