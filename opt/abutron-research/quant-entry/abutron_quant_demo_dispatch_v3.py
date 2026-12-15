#!/usr/bin/env python3
"""ABUTRON 6207 bounded quant-to-native MT5 DEMO dispatcher v3.

Strictly DEMO and one authenticated account. Genuinely prospective, frozen
Qwen-model candidates pass independent promotion. Ledger UNKNOWN before any
native order request. This never reuses the historical one-shot lease. Any
uncertain result is reconcile-only; no duplicate retry.
"""
from __future__ import annotations
import argparse,datetime as dt,fcntl,hashlib,json,math,os,re,sqlite3,stat,sys,tempfile,time
from pathlib import Path
sys.path[:0]=['/opt/apex-client-mt5','/opt/apex-client-mt5/quant-first',
             '/opt/apex-client-mt5/execution-fix','/opt/apex-client-portal','/opt/apex-signup',
             '/opt/abutron-research/quant-entry']
import apex_native_order_runtime as native
import customer_order_ledger as ledger
import abutron_quant_model_cutover_v3 as cutover
import abutron_quant_tradingagents_link_v1 as advisory_link
import abutron_quant_broker_entry_quality_v1 as entry_quality

ROOT=Path('/var/lib/abutron-quant-first/rdagent-qwen-discovery')
LEDGER=ledger.DB
DB=ROOT/'prospective.sqlite3'
GATE=ROOT/'promotion-latest.json'
BRIDGE=ROOT/'native-bridge-latest.json'
MARKET=Path('/var/lib/apex/operator-live/native-market.json')
PROVENANCE=ROOT/'dispatch-model-provenance'
REPORT=ROOT/'quant-demo-dispatch-latest.json'
CID=cutover.CID
LATENCY=11.5
MAX_DAILY_DEMO_ORDERS=3
MAX_POSITION_COUNT=13
DEMO_ONLY=True
class Denied(RuntimeError):pass

def iso():return dt.datetime.now(dt.timezone.utc).isoformat()
def epoch(x):
 t=dt.datetime.fromisoformat(str(x).replace('Z','+00:00'))
 if t.tzinfo is None:raise Denied('NAIVE_TIMESTAMP')
 return t.timestamp()
def read(p,limit=<num>):
 if p.is_symlink() or not p.is_file() or not 0<p.stat().st_size<limit:
  raise Denied('EVIDENCE_FILE_MISSING_OR_INVALID_'+p.name)
 return json.loads(p.read_text())
def atomic(p,data,private=True):
 if p.is_symlink():raise Denied('OUTPUT_SYMLINK')
 p.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
 fd,tmp=tempfile.mkstemp(prefix='.quant-native-',dir=p.parent)
 try:
  with os.fdopen(fd,'w') as out:
   json.dump(data,out,sort_keys=True,indent=2,allow_nan=False);out.write('\n')
   out.flush();os.fsync(out.fileno())
  os.chmod(tmp,0o600 if private else 0o640);os.replace(tmp,p)
 finally:
  if os.path.exists(tmp):os.unlink(tmp)
def check_owner():
 a=cutover.operator()
 if a.get('max_broker_pilot_orders_per_day')!=MAX_DAILY_DEMO_ORDERS:
  raise Denied('DAILY_ORDER_LIMIT_POLICY_INVALID')
 return a
def trusted_gate(now):
 g=cutover.fresh(GATE,'abutron.factor_discovery.mandatory_promotion_gate.v2',390)
 b=cutover.fresh(BRIDGE,'abutron.quant.native_bridge.readonly.v1',130)
 f=cutover.fresh(cutover.FORWARD,'abutron.factor_discovery.causal_forward.v1',130)
 if (b.get('source_cohort_hashes')!=g.get('model_cohorts_sha256')
     or g.get('research_candidate_models')!=f.get('model_count')
     or b.get('frozen_models')!=g.get('research_candidate_models')
     or b.get('account_suffix')!='6207'
     or g.get('demo_risk_policy_verified') is not True):
  raise Denied('FROZEN_MODEL_OR_GATE_HASH_MISMATCH')
 approved={}
 for identity,item in g['models'].items():
  if not isinstance(item,dict):raise Denied('MODEL_PROMOTION_ENTRY_MALFORMED')
  pilot=item.get('pilot_research_eligible') is True
  auto=item.get('model_auto_demo_evidence_approved') is True
  if not pilot and not auto:continue
  if item.get('prospective_positive_edge_verified') is not True:
   raise Denied('MODEL_ENTERED_PROMOTION_WITHOUT_POSITIVE_FORWARD_EDGE')
  n=item.get('nonoverlapping_observations',0);d=item.get('distinct_utc_days',0)
  l5=item.get('familywise_dayblock_lower_95_net5_bps')
  l10=item.get('familywise_dayblock_lower_95_net10_bps')
  # Two actual day blocks are needed to define the day-block variance; no 14-day timer.
  # Independently require native bid/ask and public forward evidence.
  # E-value is optional-stopping-robust for bounded utility, not raw P/L.
  import abutron_anytime_edge_v1 as anytime
  if not (g.get('fixed_200_sample_wait_removed') is True
       and g.get('sequential_stopping_method')==anytime.METHOD
       and g.get('native_bid_ask_and_historical_broker_cash_cost_required_for_pilot') is True
       and item.get('native_bid_ask_cost_shadow_statistical_pass') is True
       and item.get('public_shadow_sequential_evidence_pass') is True
       and item.get('one_sided_familywise_bounded_utility_pass') is True
       and isinstance(item.get('one_sided_familywise_evalue_log'),(float,int))
       and item['one_sided_familywise_evalue_log']>=round(anytime.LOG_E_THRESHOLD,8)
       and isinstance(n,int) and n>=2 and isinstance(d,int) and d>=2
       and isinstance(l5,(int,float)) and l5>0
       and isinstance(l10,(int,float)) and l10>0
       and item.get('invalidated_samples')==0):
   raise Denied('MODEL_PROMOTION_STATISTICS_NOT_INDEPENDENTLY_VALID')
  ver=item.get('model_version')
  if not isinstance(ver,str) or not re.fullmatch('[a-f0-9]{64}',ver):
   raise Denied('PROMOTED_MODEL_NO_IMMUTABLE_VERSION')
  if auto and item.get('model_specific_protected_fills_verified') is not True:
   raise Denied('AUTO_MODEL_BROKER_PROTECTION_PROOF_MISSING')
  approved[identity]={'model_version':ver,'stage':'AUTO_DEMO' if auto else 'CONTROLLED_DEMO_PILOT',
                      'cohort_sha256':item['cohort_sha256']}
 return g,b,approved
def due_models(now,allowed,market):
 if not allowed:return []
 if (market.get('source')!='Deriv DEMO MT5' or market.get('execution_enabled') is not False
     or not 0<=now-epoch(market.get('generated_at_utc'))<=120):
  raise Denied('BROKER_LIVE_FEED_FRESHNESS_OR_SOURCE_INVALID')
 with sqlite3.connect('file:'+str(DB)+'?mode=ro',uri=True,timeout=5) as c:
  c.execute('PRAGMA query_only=ON')
  if c.execute('pragma quick_check').fetchone()[0]!='ok':
   raise Denied('PROSPECTIVE_JOURNAL_CORRUPT')
  entries=c.execute("""SELECT symbol,factor,model_version,signal_m5,first_observed_utc,
     future_entry_m5,side,signal_bar_sha FROM signals WHERE status='WAITING'
     AND future_entry_m5<=? AND future_entry_m5>? ORDER BY future_entry_m5,symbol,factor""",
     (int(now),int(now-LATENCY))).fetchall()
 selected=[]
 for sym,factor,version,bar,first,entry,side,digest in entries:
  policy=allowed.get(sym+'|'+factor)
  if policy is None or policy['model_version']!=version:continue
  if sym not in {'Volatility 25 Index.0','Volatility 50 Index.0','Volatility 75 Index.0'}:continue # Native audited model execution subset
  if side not in ('BUY','SELL') or not re.fullmatch('[a-f0-9]{64}',digest):continue
  if not isinstance(entry,int) or not entry%300==0:continue
  if not (bar+300<=epoch(first)<entry<=now<entry+LATENCY):continue
  candles=market.get('data',{}).get(sym,{}).get('M5',[])
  matched=[x for x in candles if int(x.get('time',-1))==bar]
  if len(matched)!=1:raise Denied('MODEL_SOURCE_CANDLE_MISSING_OR_DUPLICATE')
  if hashlib.sha256(json.dumps(matched[0],sort_keys=True).encode()).hexdigest()!=digest:
   raise Denied('MODEL_SIGNAL_BAR_HASH_NOT_BROKER_ATTESTED')
  # Trading quality is evaluated using ONLY completed broker candles.
  # This veto does not create signals or enable order permission.
  try:
   entry_check=entry_quality.evaluate(candles,bar,side,sym)
  except ValueError as e:
   raise Denied('BROKER_ENTRY_QUALITY_SOURCE_INVALID_'+str(e)) from e
  if entry_check['eligible'] is not True:
   print('ABUTRON_NATIVE_ENTRY_CHASING_VETO',sym,side,factor,
         'extension_atr',entry_check.get('side_directed_extension_atr'),flush=True)
   continue
  selected.append({'symbol':sym,'factor':factor,'model_version':version,
       'signal_m5':bar,'first_observed_utc':first,'entry_m5':entry,
       'side':side,'signal_bar_sha256':digest,'stage':policy['stage'],
       'cohort_sha256':policy['cohort_sha256']})
 groups={}
 for s in selected:groups.setdefault((s['symbol'],s['entry_m5']),[]).append(s)
 clean=[]
 for key,group in sorted(groups.items()):
  if len({x['side'] for x in group})!=1:continue
  clean.append(sorted(group,key=lambda x:(x['stage']!='AUTO_DEMO',x['model_version']))[0])
 return clean

def daily_capacity(now):
 start=dt.datetime.fromtimestamp(now,dt.timezone.utc).strftime('%Y-%m-%dT00:00:00')
 with sqlite3.connect('file:'+str(LEDGER)+'?mode=ro',uri=True,timeout=6) as c:
  c.execute('PRAGMA query_only=ON')
  n=c.execute("SELECT count(*) FROM attempts WHERE connection_id=? AND created_at_utc>=?",
              (CID,start)).fetchone()[0]
 if n>=MAX_DAILY_DEMO_ORDERS:raise Denied('DAILY_DEMO_ORDER_CAP_REACHED')
 return n
def check_native(row,ea,broker,occupied,now):
 if not (ea and ea.get('protocol_version')==3 and
     ea.get('native_demo_orders_enabled') is True and ea.get('terminal_trade_allowed') is True
     and ea.get('account_trade_allowed') is True and ea.get('pending_orders')==0):
  raise Denied('MT5_V3_ORDER_PERMISSION_INVALID')
 if row[9]!=1:raise Denied('CUSTOMER_EFFECTIVE_AUTO_CONTROL_NOT_ACKNOWLEDGED')
 if len(occupied)>=MAX_POSITION_COUNT:raise Denied('PORTFOLIO_POSITION_CAPACITY_REACHED')
 if not isinstance(broker.get('equity_usd'),(int,float)) or not math.isfinite(broker['equity_usd']):
  raise Denied('BROKER_ACCOUNT_EQUITY_INVALID')
 folder=ea['files']/'ABUTRON'
 if folder.is_symlink() or not folder.is_dir() or (folder/native.REQUEST_NAME).exists():
  raise Denied('NATIVE_REQUEST_PENDING_OR_FOLDER_INVALID')
 # Ensure terminal audit and adaptive dollar risk capabilities remain current.
 native.verify_6207_audit_readiness(ea['files'],ea['nonce'],row[7],row[4])
 cap=ea['files']/('ABUTRON_OPTIONC_DERIV_CAPABILITY_V2_'+ea['nonce']+'.txt')
 if cap.is_symlink() or not cap.is_file() or not -3<=now-cap.stat().st_mtime<=15:
  raise Denied('NATIVE_ADAPTIVE_CAPABILITY_NOT_FRESH')
 lines=cap.read_text(encoding='utf-8-sig').splitlines()
 if (len(lines)!=9 or lines[:5]!=['APEX_OPTIONC_ADAPTIVE_CAPABILITY_V2',ea['nonce'],
     row[7],row[4],'DERIV'] or lines[6:]!=['1','0.10','20'] or abs(now-int(lines[5]))>18):
  raise Denied('NATIVE_ADAPTIVE_RISK_CAPABILITY_NOT_ATTESTED')
 return folder

def attempt_once(now,models):
 operator=check_owner()
 row,ea,account,occupied=cutover.account()
 check_native(row,ea,account,occupied,time.time())
 if not models:raise Denied('NO_MODEL_POSITIVE_PROSPECTIVE_PROMOTION')
 market=read(MARKET)
 due=due_models(time.time(),models,market)
 if not due:raise Denied('NO_DUE_VERIFIED_QUANT_MODEL_ENTRY')
 daily_capacity(time.time())
 folder=ea['files']/'ABUTRON'
 for cand in due:
  if cand['symbol'] in occupied:continue
  if not cand['entry_m5']<=time.time()<cand['entry_m5']+LATENCY:
   raise Denied('QUANT_SIGNAL_EXPIRED_BEFORE_NATIVE_COMMIT')
  key=ledger.expected_key(row[1],CID,cand['symbol'],cand['entry_m5']-300,cand['side'])
  receipt=folder/native.RECEIPT_DIR/(key+'.txt')
  if receipt.is_symlink() or receipt.exists():continue
  with sqlite3.connect('file:'+str(LEDGER)+'?mode=ro',uri=True,timeout=5) as c:
   c.execute('PRAGMA query_only=ON')
   if c.execute('SELECT COUNT(*) FROM attempts WHERE signal_key=?',(key,)).fetchone()[0]:
    continue
  if PROVENANCE.is_symlink():raise Denied('MODEL_PROVENANCE_DIRECTORY_UNTRUSTED')
  PROVENANCE.mkdir(parents=True,exist_ok=True,mode=0o700)
  dest=PROVENANCE/(key+'.json')
  if dest.exists() or dest.is_symlink():raise Denied('MODEL_ALREADY_ATTRIBUTED_TO_ORDER_KEY')
  proof={'broker':'Deriv','environment':'DEMO','server':'Deriv-Demo',
   'current_broker_identity_verified':True,'open_positions':len(occupied),
   'occupied_symbols':sorted(occupied),'protected_positions_reconciled':True,
   'pending_orders':0,'risk_governor_approved':True,'account_trade_authorized':True,
   'single_writer_approved':True}
  with ledger.new() as c:
   ledger.reserve(c,row[1],CID,cand['symbol'],cand['side'],
       cand['entry_m5']-300,key,proof)
  advisory=advisory_link.evidence(cand)
  provenance={'schema':'abutron.quant.demo_order_model_provenance.v1',
   'created_at_utc':iso(),'account_suffix':'6207',
   'broker':'Deriv','environment':'DEMO','signal_key':key,
   'model_version':cand['model_version'],'model_factor':cand['factor'],
   'model_stage':cand['stage'],'model_cohort_sha256':cand['cohort_sha256'],
   'source_signal_m5':cand['signal_m5'],'first_observed_utc':cand['first_observed_utc'],
   'source_signal_bar_sha256':cand['signal_bar_sha256'],
   'entry_m5':cand['entry_m5'],'symbol':cand['symbol'],'side':cand['side'],
   'initial_ledger_state':'RESERVED_NOT_YET_SENT','orders_acknowledged':0,
   'tradingagents_analysis':advisory,
   'tradingagents_can_authorize_or_veto_execution':False}
  atomic(dest,provenance)
  with ledger.new() as c:
   ledger.queue_native_adaptive_pending(c,key,account['equity_usd'])
  native.atomic_audit_client_context(folder,key,ea['nonce'],row[7],row[4],
                                     cand['symbol'],cand['side'])
  # Post-reservation recheck: a client's OFF request, revoked operator approval,
  # or revoked model proof must STOP before broker-visible native request IO.
  check_owner()
  with sqlite3.connect('file:'+str(cutover.DB)+'?mode=ro',uri=True,timeout=4) as c:
   c.execute('PRAGMA query_only=ON')
   state=c.execute('''SELECT x.broker,x.environment,x.status,t.desired_enabled,t.effective_enabled
       FROM apex_mt5_connections x JOIN apex_trade_controls t ON t.connection_id=x.id
       WHERE x.id=?''',(CID,)).fetchone()
   if state!=('Deriv','DEMO','CONNECTED',1,1):
    raise Denied('CUSTOMER_SWITCH_REVOKED_AFTER_UNKNOWN_NO_NATIVE_REQUEST')
  _,_,still_eligible=trusted_gate(time.time())
  latest=still_eligible.get(cand['symbol']+'|'+cand['factor'])
  if latest is None or latest['model_version']!=cand['model_version']:
   raise Denied('MODEL_GATE_REVOKED_AFTER_UNKNOWN_NO_NATIVE_REQUEST')
  if time.time()>=cand['entry_m5']+LATENCY:
   raise Denied('SIGNAL_EXPIRED_AFTER_DURABLE_UNKNOWN_NEVER_RETRY')
  lines=['APEX_NATIVE_ADAPTIVE_ORDER_V3',ea['nonce'],key,row[7],row[4],
     cand['symbol'],cand['side'],'AUTO','0.10','STRUCTURE_M5',
     str(int(time.time()+12)),'SEND_DEMO_ONLY']
  native.atomic_native_request(folder/native.REQUEST_NAME,lines)
  atomic(REPORT,{'schema':'abutron.quant.deriv_demo_native_dispatch.v3',
    'checked_at_utc':iso(),'status':'NATIVE_REQUEST_SUBMISSION_UNKNOWN_AWAIT_BROKER_ACK',
    'account_suffix':'6207','environment':'DEMO','signal_key_prefix':key[:12],
    'model_version':cand['model_version'],'model_stage':cand['stage'],
    'symbol':cand['symbol'],'side':cand['side'],
    'fresh_quant_model_prospective_promotion_verified':True,
    'broker_order_acknowledged':False,'safe_to_retry':False,'requested_orders':1,
    'risk_percent':0.1,'old_one_shot_reused':False})
  print('DERIV_QUANT_MODEL_NATIVE_ORDER_REQUESTED_SUBMISSION_UNKNOWN',
      cand['symbol'],cand['side'],key[:12],'RECONCILE_ONLY')
  return 1
 raise Denied('QUALIFIED_SIGNALS_DUPLICATE_OR_OCCUPIED')

def run(mode):
 if os.geteuid()!=0:raise Denied('ROOT_REQUIRED')
 now=time.time()
 if mode=='inspect':
  try:
   check_owner();row,ea,account,occupied=cutover.account();g,b,models=trusted_gate(now)
   reasons={'readiness':'READY' if models and row[9]==1 else 'WAITING_FOR_MODEL_OR_EFFECTIVE_SWITCH',
     'approved_model_count':len(models),'effective_control_on':bool(row[9]),
     'occupied_symbols':sorted(occupied),'orders_submitted_by_inspection':0}
  except Exception as e:
   reasons={'readiness':'BLOCKED','reason':str(e)[:140],
     'orders_submitted_by_inspection':0}
  print('DERIV_QUANT_DISPATCH_READINESS',json.dumps(reasons,sort_keys=True))
  return
 fd=os.open(native.ROOT/'execution-writer.lock',os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
 try:
  try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BlockingIOError:
   print('DERIV_QUANT_DISPATCH_LOCK_OCCUPIED_NO_ORDER');return
  check_owner()
  _,_,models=trusted_gate(time.time())
  try:attempt_once(time.time(),models)
  except Denied as e:
   print('DERIV_QUANT_DISPATCH_NO_ORDER',str(e)[:135])
 except (OSError,sqlite3.Error,KeyError,ValueError,TypeError) as e:
  print('DERIV_QUANT_DISPATCH_RUNTIME_EVIDENCE_ERROR',type(e).__name__,str(e)[:120])
  raise
 finally:os.close(fd)

if __name__=='__main__':
 p=argparse.ArgumentParser();x=p.add_mutually_exclusive_group(required=True)
 x.add_argument('--inspect',action='store_true');x.add_argument('--dispatch',action='store_true')
 opts=p.parse_args();run('inspect' if opts.inspect else 'dispatch')
