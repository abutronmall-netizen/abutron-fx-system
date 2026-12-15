#!/usr/bin/env python3
"""ABUTRON Deriv OFFICIAL PUBLIC spot tick intake + conservative research.
No broker auth, no MT5 credentials, no orders, no risk changes, no promotion.

Deriv public tick price is not a directly executable MT5 bid/ask. Historical
MT5 quote-basis matching and archived spread p95/commission cost references
provide research sensitivities ONLY. Actual fresh MT5 spread/slippage unknown.
"""
from __future__ import annotations
import argparse,datetime as dt,hashlib,json,math,os,sqlite3,statistics,tempfile,time
from pathlib import Path
import sys
sys.path.insert(0,'/opt/abutron-research/tick-intelligence')
import abutron_tick_intelligence_v1 as native

ROOT=Path('/var/lib/abutron-public-spot-research')
BATCH=ROOT/'latest-batch.json'
DB=ROOT/'public-spot.sqlite3'
REPORT=ROOT/'latest-report.json'
CALIB=Path('/opt/abutron-research/tick-intelligence/public_spot_calibration_v1.json')
SYMBOLS=('R_10','R_25','R_50','R_75','R_100')
RULES=('quote_momentum_30s','quote_reversion_30s',
       'quote_imbalance_30s','quote_imbalance_fade_30s','quote_acceleration')
SCHEMA='abutron.deriv.public_spot_storage.v1'
UTC=dt.timezone.utc

def utc(ts):return dt.datetime.fromtimestamp(ts,UTC).isoformat()
def hashed(p):
 with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def filejson(p,limit):
 s=p.lstat()
 if p.is_symlink() or not p.is_file() or not 0<s.st_size<limit:raise ValueError('PUBLIC_SOURCE_PATH_OR_SIZE_INVALID')
 return json.loads(p.read_text())
def check_inputs():
 calib=filejson(CALIB,30000)
 if (calib.get('schema')!='abutron.deriv.public_spot_research_calibration.v1' or
     calib.get('crossvalidated_official_public_deriv_spot_vs_native_mt5') is not True or
     calib.get('live_order_or_model_promotion_authority') is not False or
     set(calib.get('symbols',{}))!=set(SYMBOLS)):
  raise ValueError('UNTRUSTED_PUBLIC_VS_NATIVE_QUOTE_BASIS')
 batch=filejson(BATCH,4_000_000)
 if (batch.get('schema')!='abutron.deriv.public_spot_batch.v1' or
     batch.get('source_url')!='wss://api.derivws.com/trading/v1/options/ws/public' or
     batch.get('api_methods_requested')!=['active_symbols','ticks_history'] or
     batch.get('api_authenticated') is not False or
     batch.get('portfolio_or_trade_methods_called') is not False or
     batch.get('official_symbol_identity_verified') is not True or
     batch.get('quote_type')!='PUBLIC_DERIV_SPOT_NOT_MT5_LIVE_EXECUTABLE_BID_ASK' or
     set(batch.get('groups',{}))!=set(SYMBOLS) or
     batch.get('symbol_count')!=5):
  raise ValueError('API_BATCH_BROKER_IDENTITY_OR_SCOPE_INVALID')
 produced=dt.datetime.fromisoformat(batch['sampled_utc'].replace('Z','+00:00'))
 sec=(dt.datetime.now(UTC)-produced).total_seconds()
 if not -10<=sec<=240:raise ValueError('API_BATCH_DELIVERY_STALE_OR_FUTURE')
 quote_count=0;groups={}
 for symbol in SYMBOLS:
  grp=batch['groups'][symbol]
  rows=grp.get('ticks')
  if not isinstance(rows,list) or not 200<len(rows)<=7000:raise ValueError('API_HISTORY_VOLUME_WRONG')
  previous=0;parsed=[]
  for item in rows:
   if not isinstance(item,list) or len(item)!=2:raise ValueError('PUBLIC_TICK_NOT_PAIR')
   ts,price=item
   if (type(ts)!=int or ts<=previous or
     not isinstance(price,(int,float)) or not math.isfinite(price) or price<=0 or
     ts>time.time()+10 or ts<time.time()-48000):
    raise ValueError('INVALID_PUBLIC_TICK_TIMESTAMP_PRICE_ORDER')
   parsed.append((ts,float(price)));previous=ts
  if int(grp.get('earliest_epoch',-1))!=parsed[0][0] or int(grp.get('latest_epoch',-1))!=parsed[-1][0]:
   raise ValueError('DERIV_PUBLIC_HISTORY_BOUNDS_MISMATCH')
  groups[symbol]=parsed;quote_count+=len(parsed)
 if quote_count!=batch.get('tick_count'):raise ValueError('API_TOTAL_TICK_COUNT_MISMATCH')
 if max(z[-1][0] for z in groups.values())!=batch.get('batch_quote_latest_epoch'):
  raise ValueError('PUBLIC_BROKER_LATEST_EPOCH_CONFLICT')
 return calib,batch,groups

def open_db():
 if DB.is_symlink():raise ValueError('PUBLIC_TICK_DB_SYMLINK')
 conn=sqlite3.connect(DB,timeout=18)
 os.chmod(DB,0o600)
 conn.executescript("""PRAGMA journal_mode=WAL;
 CREATE TABLE IF NOT EXISTS sources(
   batch_sha256 TEXT PRIMARY KEY,received_utc TEXT NOT NULL,source_rows INTEGER NOT NULL,
   oldest_epoch INTEGER NOT NULL,newest_epoch INTEGER NOT NULL);
 CREATE TABLE IF NOT EXISTS public_quotes(
   symbol TEXT NOT NULL, epoch INTEGER NOT NULL,quote REAL NOT NULL,
   batch_sha256 TEXT NOT NULL,PRIMARY KEY(symbol,epoch));
 CREATE INDEX IF NOT EXISTS public_quote_source_idx ON public_quotes(batch_sha256);
 """)
 return conn

def ingest(conn,group,sha):
 added=duplicates=0
 ts=[r[0] for g in group.values() for r in g]
 with conn:
  for symbol,rows in group.items():
   for epoch,quote in rows:
    old=conn.execute('SELECT quote FROM public_quotes WHERE symbol=? AND epoch=?',(symbol,epoch)).fetchone()
    if old is not None:
     if abs(old[0]-quote)>1e-9:raise ValueError('PUBLIC_HISTORY_CHANGED_EXISTING_QUOTE')
     duplicates+=1;continue
    conn.execute('INSERT INTO public_quotes VALUES(?,?,?,?)',(symbol,epoch,quote,sha))
    added+=1
  conn.execute('INSERT OR IGNORE INTO sources VALUES(?,?,?,?,?)',
   (sha,dt.datetime.now(UTC).isoformat(),sum(len(x) for x in group.values()),min(ts),max(ts)))
 return added,duplicates

def costed_outcome(spot0,spot1,side,spread_reference,commission,slippage_bps):
 if side not in (-1,1) or min(spot0,spot1)<=0:raise ValueError('INVALID_PUBLIC_RESEARCH_PRICE')
 return side*10000*math.log(spot1/spot0)-spread_reference-commission-slippage_bps

def sample_rows(group,calib):
 ts=[e*1000 for e,_ in group]
 # Pass a synthetic spread=0 to compute past midprice-only features, never
 # mistake that for observed MT5 executable spread.
 rows=[(e*1000,px,px) for e,px in group]
 anchor=ts[0]+90000;limit=ts[-1]-native.HORIZON_MS-4000
 sample=[]
 while anchor<=limit:
  i=native.price_on_or_after(ts,anchor,5000)
  j=native.price_on_or_after(ts,anchor+native.HORIZON_MS,5000)
  if i is not None and j is not None and j>i:
   features=native.features(rows,ts,i)
   if features is not None:sample.append((i,j,features))
  anchor+=native.INTERVAL_MS
 return rows,ts,sample

def evaluate(group,metadata):
 quote_rows,ts,samples=sample_rows(group,metadata)
 spread=float(metadata['historical_observed_spread_p95_bps'])
 commission=float(metadata['historical_broker_deal_commission_reference_bps'])
 if spread<0 or commission<0:raise ValueError('COST_REFERENCE_INVALID')
 n=len(samples);a=int(n*.6);b=int(n*.8)
 folds={'development_research':samples[:a],'chronological_validation':samples[a:b],
        'terminal_historical_replay':samples[b:]}
 out={}
 for rule in RULES:
  segments={}
  for part,events in folds.items():
   results={key:[] for key in (0,1,5,10)}
   days=set()
   for i,j,features in events:
    side=native.choice(rule,features,0)
    if side==0:continue
    spot0=quote_rows[i][1];spot1=quote_rows[j][1]
    for stress in results:
     results[stress].append(costed_outcome(spot0,spot1,side,spread,commission,stress))
    days.add(dt.datetime.fromtimestamp(quote_rows[i][0]/1000,UTC).date().isoformat())
   k=len(results[0])
   segments[part]={
    'nonoverlap_quote_signals':k,'distinct_utc_days':len(days),
    'historical_midpoint_quote_minus_p95_spread_commission_net5_mean_bps':
      round(statistics.mean(results[5]),5) if k else None,
    'historical_midpoint_quote_minus_p95_spread_commission_net10_mean_bps':
      round(statistics.mean(results[10]),5) if k else None,
    'hypothetical_slippage_stress_bps':{str(z):round(statistics.mean(values),5) if values else None for z,values in results.items()},
    'native_broker_model_attributed_real_order_fills':0}
  out[rule]={'historical_segments':segments,
    'sample_count_all_models':len(samples),
    'eligible_for_native_execution':False,
    'quote_source_live_mt5_executable_prices_unverified':True}
 return {'source_ticks':len(group),'chronological_nonoverlap_decisions':len(samples),
         'historical_broker_p95_spread_cost_bps':spread,'historical_broker_commission_cost_bps':commission,
         'model_research':out,'model_promotion_approved_count':0}

def save_report(doc):
 if REPORT.is_symlink():raise ValueError('PUBLIC_SPOT_REPORT_SYMLINK')
 fd,tmp=tempfile.mkstemp(prefix='.deriv-public-spot-',dir=str(REPORT.parent))
 try:
  with os.fdopen(fd,'w') as f:
   json.dump(doc,f,indent=2,sort_keys=True,allow_nan=False)
   f.write('\n');f.flush();os.fsync(f.fileno())
  os.chmod(tmp,0o600);os.replace(tmp,REPORT)
 finally:
  if os.path.exists(tmp):os.unlink(tmp)

def run():
 calib,batch,groups=check_inputs()
 h=hashed(BATCH);conn=open_db()
 try:
  added,duplicates=ingest(conn,groups,h)
  counts={}
  model={}
  for sym in SYMBOLS:
   # Preserve the full append-only quote archive, but bound each research run
   # to the latest seven calendar days to avoid cumulative production CPU load.
   full_count=conn.execute('SELECT count(*) FROM public_quotes WHERE symbol=?',(sym,)).fetchone()[0]
   rows=conn.execute('SELECT epoch,quote FROM public_quotes WHERE symbol=? AND epoch>=(SELECT max(epoch) FROM public_quotes WHERE symbol=?)-? ORDER BY epoch',
                     (sym,sym,7*86400)).fetchall()
   if len(rows)<200:raise ValueError('PUBLIC_QUOTE_STORAGE_SAMPLE_MISSING')
   ticks=[r[0] for r in rows]
   latest=ticks[-1]
   gap=[ticks[i]-ticks[i-1] for i in range(1,len(ticks))]
   if any(z<=0 for z in gap):raise ValueError('PUBLIC_QUOTE_DB_DUPLICATE_TIME')
   counts[sym]={'stored_quotes':full_count,'research_window_quotes':len(rows),
      'research_max_window_seconds':7*86400,
      'first_research_quote_utc':utc(ticks[0]),'last_quote_utc':utc(latest),
      'max_gap_seconds':max(gap),'gaps_over_10sec':sum(z>10 for z in gap),
      'distinct_utc_days':len({dt.datetime.fromtimestamp(z,UTC).date().isoformat() for z in ticks}),
      'last_quote_age_seconds':round(time.time()-latest,1)}
   model[sym]=evaluate(rows,calib['symbols'][sym])
  sourcecount=conn.execute('select count(*) from sources').fetchone()[0]
 finally:conn.close()
 current=max(z['last_quote_age_seconds'] for z in counts.values())
 latest=max(dt.datetime.fromisoformat(v['last_quote_utc']).timestamp() for v in counts.values())
 report={'schema':SCHEMA,'checked_at_utc':dt.datetime.now(UTC).isoformat(),
  'status':'DERIV_PUBLIC_SPOT_RESEARCH_FEED_ACTIVE' if current<=120 else 'DERIV_PUBLIC_SPOT_RESEARCH_SOURCE_STALE',
  'source':'DERIV_OFFICIAL_NO_AUTH_PUBLIC_WEBSOCKET_SPOT_TICKS',
  'public_api_symbol_identity_verified':True,'historically_correlated_with_authenticated_mt5':True,
  'latest_batch_sha256':h,'calibration_sha256':hashed(CALIB),
  'api_sources_imported':sourcecount,'batch_timestamps_imported':sum(len(x) for x in groups.values()),
  'new_unique_quotes_this_run':added,'identical_overlap_replayed_this_run':duplicates,
  'all_stored_ticks':sum(z['stored_quotes'] for z in counts.values()),
  'rolling_research_quote_window_days':7,
  'research_window_quotes':sum(z['research_window_quotes'] for z in counts.values()),
  'last_api_quote_epoch':int(latest),'last_api_quote_utc':utc(latest),
  'max_symbol_source_lag_sec':current,'symbols':counts,
  'cost_stress_uses_archived_mt5_spread_p95_and_commissions_not_actual_current_spread':True,
  'true_requested_price_to_model_specific_fill_slippage_not_proven':True,
  'public_api_quote_is_not_native_mt5_live_ask_or_executable_bid':True,
  'future_native_mql5_tick_continuity_not_claimed':True,
  'model_symbol_combinations':len(SYMBOLS)*len(RULES),
  'models':model,'models_approved_for_native_mt5_orders':0,
  'client_risk_or_trade_authority_changed':False,'broker_order_requests_issued':0}
 save_report(report)
 print('ABUTRON_DERIV_PUBLIC_SPOT_INGEST','NEW',added,'OVERLAP',duplicates,
   'TOTAL',report['all_stored_ticks'],'SYMBOLS',len(SYMBOLS),
   'MODEL_RULES',report['model_symbol_combinations'],'SOURCE_MAX_AGE_S',current,
   'NATIVE_ORDERS',0,flush=True)

def selftest():
 import math as mt
 p0=100.;p1=101.
 x=costed_outcome(p0,p1,1,.7,1.2,5)
 assert x<10000*mt.log(p1/p0)-5.
 y=costed_outcome(p0,99.,-1,.7,1.2,5)
 assert y<10000*mt.log(p0/99.)-5.
 assert native.HORIZON_MS<native.INTERVAL_MS
 assert len(RULES)==5 and 'lowspread_quote_momentum' not in RULES
 print('PUBLIC_SPOT_INTELLIGENCE_SELF_TEST_PASS causal_window no_ask_spread_fabrication conservative_cost_no_trading',flush=True)

def main():
 p=argparse.ArgumentParser()
 p.add_argument('--self-test',action='store_true')
 arg=p.parse_args()
 selftest()
 if not arg.self_test:run()
if __name__=='__main__':main()
