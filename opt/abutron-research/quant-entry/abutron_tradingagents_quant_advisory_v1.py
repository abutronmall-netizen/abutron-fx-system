#!/usr/bin/env python3
"""ABUTRON TradingAgents pre-entry model advice, Deriv DEMO broker-only.
Official TradingAgentsGraph quick analyst. Independent quantitative model owns
promotion; deterministic risk owns order approval. No native order access.
"""
from __future__ import annotations
import argparse,datetime as dt,hashlib,json,math,os,re,sqlite3,stat,sys,tempfile,time
from pathlib import Path
sys.path[:0]=['/opt/apex/runtime','/opt/apex-client-mt5']
import apex_fast_scanner as fast
import abutron_selective_tradingagents_v1 as ta

DB=Path('/var/lib/abutron-quant-first/rdagent-qwen-discovery/prospective.sqlite3')
MARKET=Path('/var/lib/apex/operator-live/native-market.json')
OUT=Path('/var/lib/abutron-tradingagents-quant-advisory')
REVIEW_DIR=OUT/'reviews'
STATUS=OUT/'latest.json'
MODEL=ta.MODEL
ALLOWED=frozenset({'Volatility 10 Index.0','Volatility 25 Index.0',
 'Volatility 50 Index.0','Volatility 75 Index.0','Volatility 100 Index.0'})
HEARTBEAT_MAX=110
MAX_MODEL_ANALYSIS_AGE=240
MAX_PENDING_HORIZON=300
HEX64=re.compile('^[a-f0-9]{64}$')
class Rejected(ValueError):pass
def now_utc():return dt.datetime.now(dt.timezone.utc)
def date(ts):return dt.datetime.fromtimestamp(ts,dt.timezone.utc).isoformat()
def timestamp(t):
 x=dt.datetime.fromisoformat(str(t).replace('Z','+00:00'))
 if x.tzinfo is None:raise Rejected('TIMESTAMP_HAS_NO_TIMEZONE')
 return x.timestamp()
def protected_read(p,maxsize=<num>):
 st=p.lstat()
 if not stat.S_ISREG(st.st_mode) or not 0<st.st_size<=maxsize:
  raise Rejected('SOURCE_NOT_REGULAR_OR_TRUSTWORTHY')
 return json.loads(p.read_text())
def write_atom(path,body):
 if path.is_symlink():raise Rejected('UNTRUSTED_OUTPUT_SYMLINK')
 path.parent.mkdir(parents=True,exist_ok=True,mode=0o750)
 fd,tmp=tempfile.mkstemp(prefix='.ta-quant-',dir=path.parent)
 try:
  with os.fdopen(fd,'w') as f:
   json.dump(body,f,sort_keys=True,allow_nan=False,indent=2);f.write('\n')
   f.flush();os.fsync(f.fileno())
  os.chmod(tmp,0o640);os.replace(tmp,path)
 finally:
  if os.path.exists(tmp):os.unlink(tmp)
def verify_market(now):
 market=protected_read(MARKET)
 if market.get('source')!='Deriv DEMO MT5' or market.get('execution_enabled') is not False:
  raise Rejected('NATIVE_BROKER_SOURCE_OR_EXECUTION_SCOPE_INVALID')
 t=timestamp(market.get('generated_at_utc'))
 if not -15<=now-t<=HEARTBEAT_MAX:
  raise Rejected('NATIVE_BROKER_FEED_STALE')
 return market
def candidates(now,market):
 with sqlite3.connect('file:'+str(DB)+'?mode=ro',uri=True,timeout=4) as c:
  c.execute('PRAGMA query_only=ON')
  rows=c.execute("""SELECT symbol,factor,model_version,signal_m5,first_observed_utc,
     future_entry_m5,side,signal_bar_sha FROM signals
     WHERE status='WAITING' AND future_entry_m5>? AND future_entry_m5<=?
     ORDER BY future_entry_m5,symbol,factor""",
     (int(now),int(now+MAX_PENDING_HORIZON))).fetchall()
 all_groups={}
 for symbol,factor,version,bar,first,entry,side,digest in rows:
  if symbol not in ALLOWED or side not in ('BUY','SELL'):
   continue
  if not (isinstance(version,str) and HEX64.fullmatch(version)
   and isinstance(digest,str) and HEX64.fullmatch(digest)
   and type(bar) is int and type(entry) is int and
   bar%300==0 and entry%300==0 and entry==bar+600):
   continue
  observed=timestamp(first)
  if not (bar+300<=observed<entry and observed<=now
      and 0<=now-(bar+300)<=MAX_MODEL_ANALYSIS_AGE):
   continue
  candles=market.get('data',{}).get(symbol,{}).get('M5',[])
  if not isinstance(candles,list) or not candles:continue
  matching=[item for item in candles if item.get('time')==bar]
  if (len(matching)!=1 or candles[-1].get('time')!=bar or
      hashlib.sha256(json.dumps(matching[0],sort_keys=True).encode()).hexdigest()!=digest):
   continue
  group=(symbol,side,bar,entry,digest)
  all_groups.setdefault(group,set()).add(version)
 result=[]
 for (symbol,side,bar,entry,digest),versions in all_groups.items():
  label=hashlib.sha256(json.dumps((symbol,side,bar,entry,digest),separators=(',',':')).encode()).hexdigest()
  result.append({'symbol':symbol,'side':side,'signal_m5':bar,
    'future_entry_m5':entry,'signal_bar_sha256':digest,
    'source_signal_key':label,'frozen_model_versions':sorted(versions)})
 # One LLM inference per unique broker-bar/side, not one per factor version.
 return sorted(result,key=lambda x:(x['future_entry_m5'],x['symbol'],x['side']))
def evaluate(market,candidate,call_model=True):
 symbol,bar,side=candidate['symbol'],candidate['signal_m5'],candidate['side']
 data=market['data'][symbol]
 # All timeframes must be broker-native as-of the signal bar, not future information.
 indicators={}
 for tf in ta.FRAMES[1:]:
  bars=data.get(tf)
  if not isinstance(bars,list) or len(bars)<65:
   raise Rejected('INSUFFICIENT_BROKER_TIMEFRAME_'+tf)
  if bars[-1].get('time',2**65)>bar:
   raise Rejected('TIMEFRAME_DATA_FROM_AFTER_SIGNAL_'+tf)
  indicators[tf]=fast.frame_state(bars)
 _,fingerprint=ta.validate_evidence('Deriv DEMO MT5',symbol,bar,side,indicators)
 doc={**candidate,'schema':'abutron.tradingagents.quant_broker_only_advisory.v1',
  'checked_at_utc':now_utc().isoformat(),'tradingagents_model':MODEL,
  'framework':'TradingAgentsGraph selective broker-only analyst',
  'evidence_sha256':fingerprint,
  'status':'ADVISORY_NOT_EVALUATED','advisory_direction':'HOLD',
  'agrees_with_quant_model':False,
  'model_promotion_modified':False,'risk_authorization_modified':False,
  'trading_authority':False,'orders_submitted':0}
 if call_model:
  try:
   outcome=ta.review('Deriv DEMO MT5',symbol,bar,side,indicators)
   if outcome.get('evidence_sha256')!=fingerprint:
    raise Rejected('QUANT_ADVISORY_FINGERPRINT_MISMATCH')
   doc['status']='ADVISORY_COMPLETED'
   doc['advisory_direction']=outcome['raw_model_direction']
   doc['agrees_with_quant_model']=(outcome['raw_model_direction']==side)
   doc['llm_latency_seconds']=outcome['latency_seconds']
   doc['model_response_valid']=(outcome['analysis'] in ('BUY','SELL','HOLD'))
  except Exception as e:
   doc['status']='ADVISORY_UNAVAILABLE'
   doc['reason']=type(e).__name__+':'+str(e)[:150]
 else:
  doc['status']='ADVISORY_PRECHECK_ONLY'
 return doc
def run(mode):
 now=time.time();market=verify_market(now);pending=candidates(now,market)
 REVI=REVIEW_DIR;REVI.mkdir(parents=True,exist_ok=True,mode=0o750)
 cache={}
 already=0
 for cand in pending:
  key=cand['source_signal_key']
  path=REVI/(key+'.json')
  if path.exists():
   prior=protected_read(path,20000)
   if (prior.get('source_signal_key')!=key or
       prior.get('signal_bar_sha256')!=cand['signal_bar_sha256'] or
       prior.get('side')!=cand['side']):
    raise Rejected('IMMUTABLE_ADVISORY_IDENTITY_CONFLICT')
   if prior.get('status')=='ADVISORY_COMPLETED':
    already+=1
    continue
   # A transient model-client failure must never be mistaken for an
   # immutable completed review. Retry on a later run if still causal.
   if prior.get('status')=='ADVISORY_UNAVAILABLE' and (
      now-timestamp(prior['checked_at_utc']))<45:
    already+=1
    continue
  cache[key]=(cand,path)
 if mode=='inspect':
  print('TRADINGAGENTS_QUANT_RESEARCH_READINESS',json.dumps({
    'status':'READY','model':MODEL,'due_prospective_groups':len(pending),
    'unreviewed_groups':len(cache),'cached_groups':already,
    'trading_authority':False,'orders_sent':0}))
  return
 reviewed=0;selected=None;outcome=None
 if cache:
  selected,path=next(iter(cache.values()))
  try:
   outcome=evaluate(market,selected,call_model=True)
  except Exception as e:
   outcome={**selected,'schema':'abutron.tradingagents.quant_broker_only_advisory.v1',
      'checked_at_utc':now_utc().isoformat(),'status':'ADVISORY_UNAVAILABLE',
      'reason':type(e).__name__+':'+str(e)[:140],
      'advisory_direction':'HOLD','trading_authority':False,
      'orders_submitted':0,'model_promotion_modified':False,
      'risk_authorization_modified':False}
  write_atom(path,outcome);reviewed=1
 status={'schema':'abutron.tradingagents.quant_advisory_scheduler.v1',
  'checked_at_utc':now_utc().isoformat(),'status':'ADVISORY_RUNNING',
  'broker':'Deriv','environment':'DEMO','account_suffix':'6207',
  'model':MODEL,'prospective_groups_available':len(pending),
  'pending_reviews':max(0,len(cache)-reviewed),
  'reviewed_this_run':reviewed,
  'last_review_symbol':selected['symbol'] if selected else None,
  'last_review_status':outcome.get('status') if outcome else None,
  'no_direct_broker_orders':True,'trading_authority':False,
  'order_execution_modified':False,'orders_sent':0}
 write_atom(STATUS,status)
 print('TRADINGAGENTS_QUANT_ADVISORY',status['last_review_status'],
  'reviews_this_run',reviewed,'remaining',status['pending_reviews'],'broker_orders',0)
def main():
 ap=argparse.ArgumentParser();x=ap.add_mutually_exclusive_group(required=True)
 x.add_argument('--inspect',action='store_true')
 x.add_argument('--once',action='store_true')
 arg=ap.parse_args();run('inspect' if arg.inspect else 'once')
if __name__=='__main__':main()
