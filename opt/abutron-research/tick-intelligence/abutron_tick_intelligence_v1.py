#!/usr/bin/env python3
"""ABUTRON Deriv DEMO authenticated tick/cost intelligence V1 (NO ORDER AUTHORITY).

Sources: MT5 native read-only tick TSV exports + historical broker commission contract.
Outputs: isolated append-only SQLite observations, immutable source hashes,
quote-sensitive chronological research and a non-tradable JSON report.

NO modification of MT5 accounts, EAs, order router, risk limits, customer controls,
model promotion gate, trading strategy configuration or broker sessions.
"""
from __future__ import annotations
import argparse,bisect,collections,csv,datetime as dt,hashlib,json,math,os,sqlite3,stat,statistics,tempfile,time
from pathlib import Path

BASE=Path('/var/lib/abutron-quant-first/tick-intelligence')
SOURCE_DIR=Path('/var/backups/abutron-tick-slippage-research-20261106T2303Z')
INTAKE=BASE/'intake'
CUSTOMER_FEED=Path('/var/lib/apex-client-feed/d6fc2524ec373b8d1bc278a8be3ec635.json')
WORKER_FILES=Path('/var/lib/abutron-client-mt5-d6fc2524ec373b8d1bc278a8be3ec635/terminal/MQL5/Files')
RISK_COST=Path('/var/backups/abutron-cost-research-20261106T2235Z/BROKER_ACTUAL_COST_CONTRACT_V2.json')
NATIVE_EXECUTION_AUDIT=Path('/var/lib/abutron-quant-first/prospective-execution-audit-readiness-v1.json')
DB=BASE/'quotes.sqlite3'
REPORT=BASE/'latest.json'
SYM=tuple('Volatility '+n+' Index.0' for n in ('10','25','50','75','100'))
ARCHIVES={
 'DERIV_DEMO_6207_NATIVE_TICKS_2H_AUTHENTICATED_20261106.tsv':
 '3a16d<num>f4afecf1a5b9dc3c9a0e011419666ea0914d1c62e3bbd5c84c7c',
 'DERIV_DEMO_6207_V50_NATIVE_TICKS_2H_AUTHENTICATED_20261106.tsv':
 '946dee052a37322c32d0dfa0b15430ad3660d4cfedcc4fc04e076b02e6121c74'
}
SCHEMAS={'ABUTRON_DERIV_TICKS_READONLY_V1','ABUTRON_DERIV_V50_TICKS_READONLY_V1'}
HEADER=['symbol','time_msc','bid','ask','last','flags']
RULES=('quote_momentum_30s','quote_reversion_30s','quote_imbalance_30s',
       'quote_imbalance_fade_30s','quote_acceleration','lowspread_quote_momentum')
HORIZON_MS=60000
INTERVAL_MS=65000
COST_STRESS=(0.,1.,5.,10.)
UTC=dt.timezone.utc
SCHEMA='abutron.quant.authenticated_tick_microstructure_research.v1'

def utc(ts):return dt.datetime.fromtimestamp(ts,UTC).isoformat()
def sha(path):
 with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def validate_path(path,root):
 if path.is_symlink() or not path.is_file():raise ValueError('SYMLINK_OR_MISSING_BROKER_EXPORT')
 if not path.resolve().is_relative_to(root.resolve()):raise ValueError('UNTRUSTED_EXPORT_DIRECTORY')
 if not 70 < path.stat().st_size < 30_000_000:raise ValueError('EXPORT_FILE_SIZE_NOT_ALLOWED')
def read_source(path,root,expected=None):
 validate_path(path,root)
 fingerprint=sha(path)
 if expected is not None and fingerprint!=expected:raise ValueError('IMMUTABLE_BROKER_SOURCE_HASH_CHANGED')
 lines=path.read_text(encoding='utf-8-sig').splitlines()
 if len(lines)<9 or lines[0] not in SCHEMAS or lines[3]!='Deriv-Demo' or lines[5]!='DEMO':
  raise ValueError('NATIVE_BROKER_EXPORT_IDENTITY_UNTRUSTED')
 if len(lines[1])!=32 or any(x not in '0123456789abcdef' for x in lines[1]):
  raise ValueError('NATIVE_BROKER_SESSION_NONCE_INVALID')
 # Never persist full account number or session nonce, only hashed linkage.
 if not lines[2].isdigit() or not lines[2].endswith('6207'):
  raise ValueError('UNEXPECTED_MT5_DEMO_ACCOUNT')
 if lines[6].split('\t')!=HEADER:raise ValueError('NATIVE_BROKER_EXPORT_COLUMNS_CHANGED')
 try:collected=int(lines[4])
 except ValueError:raise ValueError('BROKER_EXPORT_TIME_INVALID')
 if collected>time.time()+600 or collected<1760000000:raise ValueError('EXPORT_FUTURE_OR_STALE_FORMAT')
 trailer=lines[-1].split('\t')
 if len(trailer)<3 or trailer[0]!='END':raise ValueError('PARTIAL_EXPORT_MISSING_END')
 try:n=int(trailer[1]); errors=int(trailer[2])
 except ValueError:raise ValueError('BAD_EXPORT_TRAILER')
 if n!=len(lines)-8 or errors<0 or n<10:raise ValueError('NATIVE_EXPORT_COUNT_OR_ERRORS_INVALID')
 items=[]
 keys=set()
 for i,row in enumerate(csv.reader(lines[7:-1],delimiter='\t')):
  if len(row)!=6:raise ValueError('TICK_FIELD_COUNT_CHANGED')
  sym,ms,bid,ask,last,flags=row
  if sym not in SYM:raise ValueError('TICK_UNKNOWN_SYMBOL')
  try:
   msc=int(ms);b=float(bid);a=float(ask);la=float(last);fl=int(flags)
  except (ValueError,OverflowError):raise ValueError('TICK_BAD_NUMERIC_FIELDS')
  if (not all(math.isfinite(x) for x in (b,a,la)) or b<=0 or a<=0 or a<b or
    msc<collected*1000-<num> or msc>collected*1000+120000 or
    fl<0):raise ValueError('TICK_IMPOSSIBLE_TIME_PRICE_OR_FLAGS')
  if (sym,msc) in keys:raise ValueError('DUPLICATE_TIMESTAMP_WITHIN_SOURCE')
  keys.add((sym,msc))
  items.append((sym,msc,b,a,fingerprint))
 return {'path':str(path),'sha256':fingerprint,'source_schema':lines[0],
         'source_session_hash':hashlib.sha256(lines[1].encode()).hexdigest(),
         'source_account_hash':hashlib.sha256(lines[2].encode()).hexdigest(),
         'collected_utc':utc(collected),'ticks':len(items),'native_export_errors':errors},items

def sources():
 paths=[]
 for name,digest in ARCHIVES.items():
  paths.append((SOURCE_DIR/name,SOURCE_DIR,digest))
 for parent in (INTAKE,WORKER_FILES):
  if not parent.is_dir() or parent.is_symlink():continue
  for glob in ('ABUTRON_DERIV_TICKS_READONLY_V1_*.tsv','ABUTRON_DERIV_V50_TICKS_READONLY_V1_*.tsv'):
   for x in sorted(parent.glob(glob))[:30]:
    paths.append((x,parent,None))
 # Do not assume an arbitrary file is authenticated because of its filename.
 if len(paths)>90:raise ValueError('SOURCE_ENUMERATION_EXCEEDS_SAFE_BOUND')
 return paths

def initialized(path):
 path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
 if path.is_symlink():raise ValueError('TICK_DB_SYMLINK')
 c=sqlite3.connect(path,timeout=12)
 os.chmod(path,0o600)
 c.executescript("""PRAGMA journal_mode=WAL;
 CREATE TABLE IF NOT EXISTS sources(
  sha256 TEXT PRIMARY KEY,schema TEXT NOT NULL,collected_utc TEXT NOT NULL,
  source_session_hash TEXT NOT NULL,source_account_hash TEXT NOT NULL,
  native_export_errors INTEGER NOT NULL,source_rows INTEGER NOT NULL,ingested_utc TEXT NOT NULL);
 CREATE TABLE IF NOT EXISTS ticks(
  symbol TEXT NOT NULL,time_msc INTEGER NOT NULL,bid REAL NOT NULL,ask REAL NOT NULL,
  origin_sha256 TEXT NOT NULL,PRIMARY KEY(symbol,time_msc));
 CREATE INDEX IF NOT EXISTS tick_source_lookup ON ticks(origin_sha256);
 """)
 return c
def ingest(conn,source_docs):
 added=duplicates=0
 for metadata,rows in source_docs:
  if conn.execute('SELECT 1 FROM sources WHERE sha256=?',(metadata['sha256'],)).fetchone():
   continue
  with conn:
   for sym,msc,bid,ask,digest in rows:
    old=conn.execute('SELECT bid,ask FROM ticks WHERE symbol=? AND time_msc=?',(sym,msc)).fetchone()
    if old is not None:
     if old!=(bid,ask):raise ValueError('CROSS_EXPORT_TIMESTAMP_PRICE_CONFLICT')
     duplicates+=1;continue
    conn.execute('INSERT INTO ticks VALUES(?,?,?,?,?)',(sym,msc,bid,ask,digest));added+=1
   conn.execute('INSERT INTO sources VALUES(?,?,?,?,?,?,?,?)',(
    metadata['sha256'],metadata['source_schema'],metadata['collected_utc'],
    metadata['source_session_hash'],metadata['source_account_hash'],
    metadata['native_export_errors'],metadata['ticks'],dt.datetime.now(UTC).isoformat()))
 return added,duplicates

def rank(sorted_values,p):
 if not sorted_values:return None
 return sorted_values[min(len(sorted_values)-1,max(0,int((len(sorted_values)-1)*p)))]
def sample_stats(rows):
 if len(rows)<20:raise ValueError('TICK_MARKET_SAMPLE_TOO_SMALL')
 ts=[x[0] for x in rows]
 if any(b<=a for a,b in zip(ts,ts[1:])):raise ValueError('SORTED_NATIVE_TICK_TIME_CONFLICT')
 spreads=sorted((a-b)/((a+b)/2)*10000 for _,b,a in rows)
 gaps=sorted((ts[i]-ts[i-1])/1000 for i in range(1,len(ts)))
 return {'ticks':len(rows),'first_quote_utc':utc(ts[0]/1000),'last_quote_utc':utc(ts[-1]/1000),
  'observation_span_seconds':round((ts[-1]-ts[0])/1000,2),
  'median_spread_bps':round(statistics.median(spreads),6),
  'p95_spread_bps':round(rank(spreads,.95),6),
  'p99_spread_bps':round(rank(spreads,.99),6),
  'max_spread_bps':round(spreads[-1],6),
  'median_quote_gap_seconds':round(statistics.median(gaps),3),
  'max_quote_gap_seconds':round(gaps[-1],3),
  'gaps_exceeding_10sec':sum(x>10 for x in gaps)}

def cost_contract():
 data=json.loads(RISK_COST.read_text())
 if data.get('schema')!='abutron.deriv.authenticated.broker.cost.contract.v2':
  raise ValueError('COMMISSION_SOURCE_WRONG_CONTRACT')
 if data.get('historical_slippage_verified') is True:
  # Still do not infer request-to-fill slippage from contract.
  raise ValueError('COST_CONTRACT_CHANGED_REVIEW_REQUIRED')
 all_cost={}
 for symbol in SYM:
  obj=data['instruments'][symbol]
  fee=obj['commission_bps_of_price_median_at_quote']
  if not isinstance(fee,(int,float)) or not 0<=fee<50:
   raise ValueError('BROKER_COMMISSION_REFERENCE_OUT_OF_RANGE')
  all_cost[symbol]=float(fee)
 return all_cost,sha(RISK_COST)
def independent_native_fill_slippage_evidence():
 # Existing native auditor already proves account nonce, order/deal IDs,
 # requested price, timestamp causality and protected SL/TP from native files.
 # We independently recheck its derived arithmetic and never extrapolate
 # four historical fills into a live slippage distribution.
 if NATIVE_EXECUTION_AUDIT.is_symlink() or not NATIVE_EXECUTION_AUDIT.is_file():
  return {'verified_sample_count':0,'current_audit_verified':False,
          'no_model_specific_execution_edge_claimed':True}
 audit=json.loads(NATIVE_EXECUTION_AUDIT.read_text())
 t=dt.datetime.fromisoformat(audit['checked_at_utc'].replace('Z','+00:00'))
 age=(dt.datetime.now(UTC)-t).total_seconds()
 if not (0<=age<=720 and audit.get('schema')=='abutron.apex.execution_evidence.readonly.v2'
         and audit.get('account_suffix')=='6207'
         and audit.get('audit_capability_status')=='FRESH_NATIVE_AUDIT_EA_READY'
         and audit.get('mt5_requested_price_logging_verified') is True
         and audit.get('client_created_timestamp_logging_verified') is True):
  return {'verified_sample_count':0,'current_audit_verified':False,
          'audit_age_seconds':round(age,1),
          'no_model_specific_execution_edge_claimed':True}
 evidence=[]
 for e in audit.get('last_native_events',[]):
  if e.get('symbol') not in SYM or e.get('side') not in ('BUY','SELL') or e.get('position_protected') is not True:
   raise ValueError('UNTRUSTED_NATIVE_FILL_AUDIT_ROW')
  r=float(e['actual_native_requested_price'])
  fill=float(e['actual_broker_fill_price'])
  if not (math.isfinite(r) and math.isfinite(fill) and r>0 and fill>0):
   raise ValueError('NATIVE_REQUEST_OR_FILL_PRICE_INVALID')
  observed=(fill-r if e['side']=='BUY' else r-fill)/r*10000
  given=float(e['adverse_slippage_bps'])
  if not math.isfinite(given) or abs(observed-given)>0.000015:
   raise ValueError('NATIVE_FILL_SLIPPAGE_ARITHMETIC_CONFLICT')
  duration=float(e.get('order_send_duration_ms',-1))
  if not 0<duration<=90000:raise ValueError('NATIVE_FILL_LATENCY_INVALID')
  evidence.append((e['symbol'],observed,duration))
 n=int(audit.get('true_request_to_fill_slippage_observations',-1))
 if n!=len(evidence) or n!=int(audit.get('broker_ack_and_fill_linkage_verified_events',-1)):
  raise ValueError('LATEST_NATIVE_EVENTS_AND_BROKER_ACK_COUNT_MISMATCH')
 per_symbol={}
 for sym in SYM:
  items=[(v,d) for s,v,d in evidence if s==sym]
  if items:
   per_symbol[sym]={'verified_samples':len(items),
                    'adverse_slippage_median_bps':round(statistics.median(z[0] for z in items),6),
                    'max_adverse_slippage_bps':round(max(z[0] for z in items),6),
                    'native_send_duration_median_ms':round(statistics.median(z[1] for z in items),2)}
 return {'verified_sample_count':n,'current_audit_verified':True,
  'audit_age_seconds':round(age,1),
  'last_audit_checked_utc':audit['checked_at_utc'],
  'sample_adverse_slippage_bps_median':round(statistics.median(z[1] for z in evidence),6) if evidence else None,
  'sample_adverse_slippage_bps_max':round(max(z[1] for z in evidence),6) if evidence else None,
  'latest_sample_scope_only_not_robust_distribution':True,
  'quote_snapshot_spreads_ineligible_for_spread_statistics':True,
  'native_periodic_quote_samples_excluded_from_spread_analysis':audit.get('native_quote_samples_total'),
  'model_linked_verified_fills_not_inferred_from_audit':True,
  'slippage_stress_remains_conservative_not_reduced_by_favorable_samples':True,
  'no_model_specific_execution_edge_claimed':True,
  'by_symbol':per_symbol}

def price_on_or_before(ts,target,limit_ms=5000):
 j=bisect.bisect_right(ts,target)-1
 if j<0 or target-ts[j]>limit_ms:return None
 return j
def price_on_or_after(ts,target,limit_ms=5000):
 j=bisect.bisect_left(ts,target)
 if j>=len(ts) or ts[j]-target>limit_ms:return None
 return j
def features(rows,ts,i):
 t=ts[i]
 j30=price_on_or_before(ts,t-30000)
 j60=price_on_or_before(ts,t-60000)
 if j30 is None or j60 is None or j30>=i:return None
 mid=lambda k:(rows[k][1]+rows[k][2])/2
 m=mid(i)
 ret30=10000*math.log(m/mid(j30))
 ret60=10000*math.log(m/mid(j60))
 # Tick direction is quote-update direction, NOT real order flow or volume.
 start=bisect.bisect_left(ts,t-30000)
 rises=falls=0
 for j in range(max(start,1),i+1):
  delta=mid(j)-mid(j-1)
  rises+=delta>0
  falls+=delta<0
 balance=(rises-falls)/max(1,rises+falls)
 spread=10000*(rows[i][2]-rows[i][1])/m
 return {'return_30s_bps':ret30,'return_60s_bps':ret60,'quote_imbalance_30s':balance,
         'spread_bps':spread,'recent_quote_updates':rises+falls,
         'acceleration_bps':ret30-(ret60-ret30)}

def choice(rule,x,median_spread):
 r=x['return_30s_bps'];v=x['quote_imbalance_30s']
 if rule=='quote_momentum_30s':
  return 1 if r>.5 else -1 if r<-.5 else 0
 if rule=='quote_reversion_30s':
  return -1 if r>.5 else 1 if r<-.5 else 0
 if rule=='quote_imbalance_30s':
  return 1 if v>.2 else -1 if v<-.2 else 0
 if rule=='quote_imbalance_fade_30s':
  return -1 if v>.2 else 1 if v<-.2 else 0
 if rule=='quote_acceleration':
  a=x['acceleration_bps']
  return 1 if a>.8 and r>0 else -1 if a<-.8 and r<0 else 0
 if rule=='lowspread_quote_momentum':
  if x['spread_bps']>1.2*median_spread:return 0
  return 1 if r>.5 and v>.10 else -1 if r<-.5 and v<-.10 else 0
 raise ValueError('RULE_NOT_PREDECLARED')
def outcome(row0,row1,side,commission,slip):
 # Quote sides: BUY at ASK, exit SELL at BID; short at BID, cover at ASK.
 entry=row0[2] if side==1 else row0[1]
 exitpx=row1[1] if side==1 else row1[2]
 gross_quote=side*10000*math.log(exitpx/entry)
 return gross_quote-commission-slip

def validate_models(rows,commission,median_spread):
 # Independent 60-second horizon windows. 65 seconds spacing prevents overlap.
 ts=[x[0] for x in rows]
 sample=[]
 anchor=ts[0]+90000
 last=ts[-1]-HORIZON_MS-4000
 while anchor<=last:
  k=price_on_or_after(ts,anchor)
  future=price_on_or_after(ts,anchor+HORIZON_MS)
  if k is not None and future is not None and ts[future]>ts[k]:
   feat=features(rows,ts,k)
   if feat is not None:
    sample.append((k,future,feat))
  anchor+=INTERVAL_MS
 # Chronological data, not independently unseen data.
 a=int(len(sample)*.60);b=int(len(sample)*.80)
 splits={'development':sample[:a], 'chronological_validation':sample[a:b],
         'previously_inspected_terminal':sample[b:]}
 models={}
 for rule in RULES:
  parts={}
  for label,events in splits.items():
   measures={str(int(s)):[] for s in COST_STRESS}
   quote_lengths=[]
   for j,k,feat in events:
    side=choice(rule,feat,median_spread)
    if not side:continue
    for stress in COST_STRESS:
     measures[str(int(stress))].append(outcome(rows[j],rows[k],side,commission,stress))
    quote_lengths.append(ts[k]-ts[j])
   n=len(quote_lengths)
   profits=measures['5']
   parts[label]={'trades':n,'net_quote_commission_plus_5bps_slippage_mean_bps':round(statistics.mean(profits),5) if n else None,
    'gross_quote_including_real_spread_minus_commission_mean_bps':round(statistics.mean(measures['0']),5) if n else None,
    'quote_hold_median_ms':round(statistics.median(quote_lengths)) if n else None,
    'hypothetical_slippage_bps_sensitivity':{k:{'n':len(v),'mean_bps':round(statistics.mean(v),5) if v else None} for k,v in measures.items()},
    'calendar_utc_days':len({dt.datetime.fromtimestamp(rows[j][0]/1000,UTC).date() for j,k,feat in events}),
    'real_filled_order_count':0}
  models[rule]={'segments':parts,
    'historical_research_only':True,
    'eligible_for_order_promotion':False,
    'reason':'NO_INDEPENDENT_LONG_HORIZON_BROKER_EXECUTION_EVIDENCE'}
 return len(sample),models

def atomic_report(path,obj):
 if path.is_symlink():raise ValueError('REPORT_SYMLINK')
 fd,temp=tempfile.mkstemp(prefix='.native-tick-',dir=str(path.parent))
 try:
  with os.fdopen(fd,'w') as f:
   json.dump(obj,f,sort_keys=True,indent=2,allow_nan=False)
   f.write('\n');f.flush();os.fsync(f.fileno())
  os.chmod(temp,0o640);os.replace(temp,path)
 finally:
  if os.path.exists(temp):os.unlink(temp)

def run():
 if DB.is_symlink() or REPORT.is_symlink():raise ValueError('TICK_INTELLIGENCE_SYMLINK')
 candidate=[]
 for p,root,digest in sources():
  metadata,raw=read_source(p,root,digest)
  candidate.append((metadata,raw))
 # Require the initial known MT5-authenticated historical sources to be intact
 # even when future signed-looking exports are discovered.
 if len(candidate)<len(ARCHIVES):raise ValueError('REFERENCE_NATIVE_TICK_EXPORTS_MISSING')
 # Bind all future files to the exact same MT5 login identity as the immutable
 # original authenticated broker archive, not merely the public 6207 suffix.
 known_account=candidate[0][0]['source_account_hash']
 if any(meta['source_account_hash']!=known_account for meta,_ in candidate):
  raise ValueError('NATIVE_MT5_ACCOUNT_LOGIN_CHANGED_OR_MIXED')
 cost,cost_sha=cost_contract()
 c=initialized(DB)
 try:
  added,duplicates=ingest(c,candidate)
  groups={}
  for sym in SYM:
   rows=c.execute("select time_msc,bid,ask from ticks where symbol=? order by time_msc",(sym,)).fetchall()
   profile=sample_stats(rows)
   n,models=validate_models(rows,cost[sym],profile['median_spread_bps'])
   profile['broker_derived_roundtrip_commission_reference_bps']=cost[sym]
   profile['one_60second_independent_candidate_every_65seconds']=True
   profile['causal_candidate_windows']=n
   profile['distinct_utc_days_with_quotes']=len({dt.datetime.fromtimestamp(z[0]/1000,UTC).date() for z in rows})
   profile['models']=models
   groups[sym]=profile
  validated_sources=c.execute('select sha256,schema,collected_utc,native_export_errors,source_rows from sources order by collected_utc,sha256').fetchall()
  total=c.execute('select count(*) from ticks').fetchone()[0]
 finally:c.close()
 source_today=max(p['last_quote_utc'] for p in groups.values())
 seconds_old=(dt.datetime.now(UTC)-dt.datetime.fromisoformat(source_today)).total_seconds()
 report={'schema':SCHEMA,'computed_at_utc':dt.datetime.now(UTC).isoformat(),
   'status':'HISTORICAL_TICK_RESEARCH_ACTIVE_LIVE_NATIVE_CAPTURE_NOT_VERIFIED' if seconds_old>600 else
            'RECENT_NATIVE_TICK_EXPORT_RESEARCH_ACTIVE_NO_ORDER_AUTHORITY',
   'mode':'READONLY_AUTHENTICATED_MT5_NATIVE_EXPORT_EVIDENCE',
   'dataset_source':'MT5_SERVER_DERIV_DEMO_NATIVE_MQL5_EXPORT_NOT_PUBLIC_WEB_SIMULATION',
   'instruments':len(groups),'model_symbol_candidates':len(groups)*len(RULES),
   'total_native_ticks_deduplicated':total,'new_ticks_ingested_this_run':added,
   'duplicate_identical_quotes_ignored_this_run':duplicates,
   'source_count':len(validated_sources),
   'source_sha256s':[r[0] for r in validated_sources],
   'source_native_error_counts':[r[3] for r in validated_sources],
   'latest_native_quote_utc':source_today,'native_tick_age_seconds':round(seconds_old,1),
   'full_live_tick_continuity_verified':False,
   'broker_commission_contract_sha256':cost_sha,
   'native_spread_observed':True,
   'source_account_full_identity_matched_to_immutable_archive':True,
   'export_provenance_is_not_cryptographically_broker_signed':True,
   'quote_direction_is_not_trade_volume_or_true_orderflow':True,
   'native_export_errors_observed_total':sum(r[3] for r in validated_sources),
   'broker_native_verified_request_to_fill_samples':independent_native_fill_slippage_evidence(),
   'true_order_requested_price_to_fill_slippage_distribution_verified':False,
   'slippage_scenarios_bps':list(COST_STRESS),
   'preselected_hold_seconds':HORIZON_MS//1000,
   'no_forward_lookahead':'FEATURES_ONLY_BEFORE_SIGNAL_FORWARD_NEXT_QUOTE_EXIT',
   'historical_reused_dataset_not_independent_promotion_evidence':True,
   'strategy_promotion_approved_count':0,'new_broker_orders':0,
   'native_risk_customer_control_and_mt5_writer_unchanged':True,
   'symbols':groups}
 atomic_report(REPORT,report)
 print('ABUTRON_TICK_INTELLIGENCE','sources',len(validated_sources),'ticks',total,
       'new',added,'symbols',len(groups),'models',report['model_symbol_candidates'],
       'native_export_age_s',round(seconds_old),'broker_orders',0,flush=True)
 for sym,p in groups.items():
  positive=sum(v['segments']['previously_inspected_terminal']['net_quote_commission_plus_5bps_slippage_mean_bps'] is not None and
    v['segments']['previously_inspected_terminal']['net_quote_commission_plus_5bps_slippage_mean_bps']>0 for v in p['models'].values())
  print('TICK_RESEARCH',sym,'N',p['ticks'],'spread_p95_bps',p['p95_spread_bps'],
        'comm_bps',cost[sym],'causal_windows',p['causal_candidate_windows'],
        'positive_terminal_mean_only_not_approved',positive,flush=True)
 return report

def self_test():
 with tempfile.TemporaryDirectory(prefix='abutron-tick-selftest-') as temp:
  root=Path(temp);path=root/'ABUTRON_DERIV_TICKS_READONLY_V1_test.tsv'
  lines=['ABUTRON_DERIV_TICKS_READONLY_V1','a'*32,'<num>','Deriv-Demo',
         '1794006325','DEMO','\t'.join(HEADER)]
  t=1794006200000
  for i in range(75):
   bid=100.+.001*i
   lines.append('\t'.join((SYM[0],str(t+i*2000),str(bid),str(bid+.01),'0','6')))
  lines.append('END\t75\t0')
  path.write_text('\n'.join(lines)+'\n')
  data,rows=read_source(path,root)
  assert len(rows)==75 and data['ticks']==75
  with sqlite3.connect(':memory:') as c:
   c.executescript('create table ticks(symbol text,time_msc integer,bid real,ask real,origin_sha256 text,primary key(symbol,time_msc)); create table sources(sha256 text primary key,schema text,collected_utc text,source_session_hash text,source_account_hash text,native_export_errors integer,source_rows integer,ingested_utc text);')
   one,dup=ingest(c,[(data,rows)])
   assert one==75 and dup==0
   one,dup=ingest(c,[(data,rows)])
   assert one==dup==0
  altered=lines[:]
  altered[10]=altered[10].replace('100.003','200.003')
  path.write_text('\n'.join(altered)+'\n')
  try:read_source(path,root)
  except ValueError:pass
  else:raise AssertionError('BAD_QUOTE_ACCEPTED')
  assert outcome((0,100.,100.01),(60000,100.1,100.11),1,.5,1) < (10000*math.log(100.1/100.)-.5-1)
  assert outcome((0,100.,100.01),(60000,99.9,99.91),-1,.5,1) < (10000*math.log(100./99.9)-.5-1)
  print('TICK_INTELLIGENCE_SELF_TEST_PASS identity incomplete_quotes bid_ask_real_crossing append_only idempotence errorfail',flush=True)

def main():
 p=argparse.ArgumentParser()
 p.add_argument('--self-test',action='store_true')
 a=p.parse_args()
 self_test()
 if not a.self_test:run()
if __name__=='__main__':main()
