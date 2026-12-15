#!/usr/bin/env python3
"""ABUTRON evidence-first M5 historical walk-forward research V1.

Only reads immutable authenticated broker history; no credentials, trading APIs,
MT5 IO, execution route access, service control, or model promotion.
Candidate rules are frozen in source before evaluation. Previously inspected
historical data is NEVER called fresh prospective evidence.
"""
from __future__ import annotations
import argparse, bisect, datetime as dt, hashlib, json, math, os, sqlite3
import statistics, tempfile
from pathlib import Path

SYMBOLS = tuple('Volatility '+x+' Index.0' for x in ('10','25','50','75','100'))
RULES = ('h1_pullback_reclaim', 'h1_breakout', 'failed_breakout_fade',
         'extreme_rsi_rejection', 'squeeze_breakout', 'regime_momentum',
         'h1_wick_rejection', 'volatility_expansion')
BAR=300
H1=3600
HOLD=12
WARMUP=85
STOP_ATR=1.2
TARGET_ATR=1.8
COSTS=(5.,10.,20.)
DAY_Z=3.6
# The final 20% was exposed to previous research. It is not a fresh holdout.
SEGMENTS=(
 ('development_replay',.20,.50),
 ('walkforward_1',.50,.60),
 ('walkforward_2',.60,.70),
 ('walkforward_3',.70,.80),
 ('historically_inspected_terminal',.80,.995))
EXPECTED_SCHEMA='abutron.quant.chronological_walkforward_no_trading.v1'

def iso(t):
 return dt.datetime.fromtimestamp(t,dt.timezone.utc).isoformat()

def read_candles(db,symbol,tf):
 with sqlite3.connect('file:'+str(db)+'?mode=ro',uri=True,timeout=30) as c:
  c.execute('PRAGMA query_only=ON')
  rows=c.execute('SELECT start_time_utc,open,high,low,close FROM candles WHERE symbol=? AND timeframe=? ORDER BY start_time_utc',
                 (symbol,tf)).fetchall()
 period=BAR if tf=='M5' else H1
 if len(rows)<(2000 if tf=='M5' else 200):
  raise ValueError('BROKER_HISTORY_TOO_SHORT_'+symbol+'_'+tf)
 prev=-1
 for item in rows:
  t,o,h,l,cl=item
  if (type(t)!=int or t<=prev or t%period or
      not all(isinstance(v,(int,float)) and math.isfinite(v) and v>0 for v in (o,h,l,cl)) or
      l>min(o,cl) or h<max(o,cl)):
   raise ValueError('BROKER_HISTORY_INTEGRITY_'+symbol+'_'+tf)
  prev=t
 return rows

def indicator_rows(rows,period=BAR):
 ema9=ema34=rows[0][4]
 prev_close=rows[0][4]
 atr=slow_atr=0.0
 up=down=0.0
 signals=[]
 closed_times=[]
 for i,(t,o,h,l,c) in enumerate(rows):
  alpha9=2/10
  alpha34=2/35
  ema9=ema9+alpha9*(c-ema9)
  ema34=ema34+alpha34*(c-ema34)
  tr=max(h-l,abs(h-prev_close),abs(l-prev_close))
  atr=tr if i==0 else (atr*13+tr)/14
  slow_atr=tr if i==0 else (slow_atr*59+tr)/60
  change=c-prev_close
  up=(up*13+max(change,0))/14
  down=(down*13+max(-change,0))/14
  rsi=100 if down<1e-12 else 100-100/(1+up/down)
  signals.append((ema9,ema34,atr,slow_atr,rsi))
  closed_times.append(t+period)
  prev_close=c
 return signals,closed_times

def prepare(rows,h1):
 if len(rows)<2000:raise ValueError('REQUIRES_M5_LONG_HISTORY')
 features,times=indicator_rows(rows)
 h_features,h_times=indicator_rows(h1,H1)
 h_dirs=[]
 gaps=[0]
 for i in range(1,len(rows)):
  gaps.append(gaps[-1]+int(rows[i][0]-rows[i-1][0]!=300))
 for i,row in enumerate(rows):
  end=row[0]+300
  j=bisect.bisect_right(h_times,end)-1
  if j>=34:
   nine,thirtyfour,_,_,_=h_features[j]
   h_dirs.append(1 if nine>thirtyfour else -1 if nine<thirtyfour else 0)
  else:h_dirs.append(0)
 return features,h_dirs,gaps

def decision(name,rows,ind,h_dir,i):
 t,o,h,l,cl=rows[i]
 p=rows[i-1];pr=rows[i-3]
 ema9,ema34,atr,slow,rsi=ind[i]
 if atr<=0 or h<=l:return 0
 body=cl-o
 up=h-max(o,cl)
 low=min(o,cl)-l
 high20=max(x[2] for x in rows[i-20:i])
 low20=min(x[3] for x in rows[i-20:i])
 prev_ema9=ind[i-1][0]
 ematrend=1 if ema9>ema34 else -1 if ema9<ema34 else 0
 closeloc=(cl-l)/(h-l)
 breakout_up=cl>high20+.05*atr and body>.25*atr and (h-l)<3*atr
 breakout_dn=cl<low20-.05*atr and body<-.25*atr and (h-l)<3*atr
 if name=='h1_pullback_reclaim':
  if h_dir==1 and ematrend==1 and p[4]<prev_ema9 and cl>ema9 and 0.2*atr<body<1.2*atr and abs(cl-ema9)<.65*atr:return 1
  if h_dir==-1 and ematrend==-1 and p[4]>prev_ema9 and cl<ema9 and -1.2*atr<body<-.2*atr and abs(cl-ema9)<.65*atr:return -1
 elif name=='h1_breakout':
  if h_dir==1 and ematrend==1 and breakout_up and rsi<78:return 1
  if h_dir==-1 and ematrend==-1 and breakout_dn and rsi>22:return -1
 elif name=='failed_breakout_fade':
  if h>high20+.03*atr and cl<high20 and body<-.15*atr and up>.45*atr:return -1
  if l<low20-.03*atr and cl>low20 and body>.15*atr and low>.45*atr:return 1
 elif name=='extreme_rsi_rejection':
  if rsi<28 and cl<ema34-1.1*atr and body>0.1*atr and low>.25*atr:return 1
  if rsi>72 and cl>ema34+1.1*atr and body<-.1*atr and up>.25*atr:return -1
 elif name=='squeeze_breakout':
  if atr<.85*slow and h_dir==1 and breakout_up:return 1
  if atr<.85*slow and h_dir==-1 and breakout_dn:return -1
 elif name=='regime_momentum':
  if h_dir==1 and ematrend==1 and cl-p[4]>.15*atr and cl-pr[4]>.4*atr and .15*atr<body<1.2*atr and 0<cl-ema9<1.0*atr:return 1
  if h_dir==-1 and ematrend==-1 and p[4]-cl>.15*atr and pr[4]-cl>.4*atr and -1.2*atr<body<-.15*atr and 0<ema9-cl<1.0*atr:return -1
 elif name=='h1_wick_rejection':
  if h_dir==1 and cl>o and low>.65*atr and closeloc>.75 and abs(cl-ema9)<1.1*atr:return 1
  if h_dir==-1 and cl<o and up>.65*atr and closeloc<.25 and abs(cl-ema9)<1.1*atr:return -1
 elif name=='volatility_expansion':
  if atr>1.15*slow and h_dir==1 and ematrend==1 and breakout_up:return 1
  if atr>1.15*slow and h_dir==-1 and ematrend==-1 and breakout_dn:return -1
 else:raise ValueError('UNFROZEN_STRATEGY_'+name)
 return 0

def stop_first(rows,i,side,atr):
 """Entry at *future* next M5 open, stop-first for ambiguous bars."""
 if side not in (-1,1) or not math.isfinite(atr) or atr<=0:return None
 idx=i+1
 if idx+HOLD-1>=len(rows):return None
 entry=rows[idx][1]
 stop=entry-side*STOP_ATR*atr
 target=entry+side*TARGET_ATR*atr
 if min(stop,target)<=0:return None
 for k in range(idx,idx+HOLD):
  o,h,l,c=rows[k][1:]
  if side==1:
   if o<=stop:return side*10000*math.log(o/entry),'STOP_GAP'
   if o>=target:return side*10000*math.log(o/entry),'TARGET_GAP'
   if l<=stop:return side*10000*math.log(stop/entry),'STOP'
   if h>=target:return side*10000*math.log(target/entry),'TARGET'
  else:
   if o>=stop:return side*10000*math.log(o/entry),'STOP_GAP'
   if o<=target:return side*10000*math.log(o/entry),'TARGET_GAP'
   if h>=stop:return side*10000*math.log(stop/entry),'STOP'
   if l<=target:return side*10000*math.log(target/entry),'TARGET'
 return side*10000*math.log(rows[idx+HOLD-1][4]/entry),'TIMEOUT'

def lower_dayblock(records,cost):
 days={}
 for t,gross,why,side in records:
  day=dt.datetime.fromtimestamp(t,dt.timezone.utc).date().isoformat()
  days.setdefault(day,[]).append(gross-cost)
 if len(days)<2:return None
 vals=[statistics.mean(z) for z in days.values()]
 return statistics.mean(vals)-DAY_Z*statistics.stdev(vals)/math.sqrt(len(vals))

def summarize(records):
 n=len(records)
 dd=peak=total=0.0
 for _,gross,_,_ in records:
  total+=gross-10
  peak=max(total,peak)
  dd=max(dd,peak-total)
 stats={'trades':n,'distinct_utc_days':len({dt.datetime.fromtimestamp(t,dt.timezone.utc).date() for t,*_ in records}),
  'win_rate_gross':round(sum(g>0 for _,g,_,_ in records)/n,5) if n else None,
  'stop_first_count':sum(why.startswith('STOP') for _,_,why,_ in records),
  'take_profit_count':sum(why.startswith('TARGET') for _,_,why,_ in records),
  'max_sequential_drawdown_net10_bps':round(dd,3) if n else None,
  'trades_sha256':hashlib.sha256(json.dumps(records,separators=(',',':')).encode()).hexdigest(),
  'first_signal_utc':iso(records[0][0]) if n else None,
  'last_signal_utc':iso(records[-1][0]) if n else None}
 for stress in COSTS:
  vals=[g-stress for _,g,_,_ in records]
  lo=lower_dayblock(records,stress)
  stats[f'net{int(stress)}_mean_bps']=round(statistics.mean(vals),4) if n else None
  stats[f'net{int(stress)}_familywise_dayblock_lower95_bps']=round(lo,4) if lo is not None else None
 return stats

def walk_symbol(db,symbol):
 rows=read_candles(db,symbol,'M5')
 h1=read_candles(db,symbol,'H1')
 n=len(rows)
 features,h_dirs,gaps=prepare(rows,h1)
 scores={r:{} for r in RULES}
 for segment,frac0,frac1 in SEGMENTS:
  low=max(WARMUP,int(n*frac0))
  high=min(n-HOLD-1,int(n*frac1))
  for name in RULES:
   last_entry=-1000
   output=[]
   skipped_gaps=0
   for i in range(low,high):
    if i-last_entry<HOLD+1:continue
    # Require gapless lookback and full future stop/target window.
    if gaps[i+HOLD]-gaps[i-85]:skipped_gaps+=1;continue
    side=decision(name,rows,features,h_dirs[i],i)
    if not side:continue
    outcome=stop_first(rows,i,side,features[i][2])
    if outcome is None:continue
    gross,reason=outcome
    output.append((rows[i][0],round(gross,8),reason,side))
    last_entry=i
   scores[name][segment]={**summarize(output),'rejected_gaps':skipped_gaps}
  print('WALK_FORWARD_SEGMENT',symbol,segment,'candles',high-low,'signal_trades',
        sum(scores[r][segment]['trades'] for r in RULES),flush=True)
 # Historical research prioritization only: do not authorize trading.
 for name,parts in scores.items():
  val=[parts[s] for s in ('walkforward_1','walkforward_2','walkforward_3')]
  terminal=parts['historically_inspected_terminal']
  passes=(all(p['trades']>=20 and p['net10_familywise_dayblock_lower95_bps'] is not None
                 and p['net10_familywise_dayblock_lower95_bps']>0 for p in val)
    and terminal['trades']>=40
    and terminal['net10_familywise_dayblock_lower95_bps'] is not None
    and terminal['net20_familywise_dayblock_lower95_bps'] is not None
    and terminal['net10_familywise_dayblock_lower95_bps']>0
    and terminal['net20_familywise_dayblock_lower95_bps']>0)
  parts['historical_research_shortlist_only']=passes
  parts['promoted_for_execution']=False
 return {'m5_candles':n,'h1_candles':len(h1),
         'm5_start_utc':iso(rows[0][0]),'m5_end_utc':iso(rows[-1][0]),
         'historical_segments':scores}

def atomic(path,obj):
 if path.is_symlink() or path.exists():raise ValueError('RESEARCH_OUTPUT_EXISTS_REFUSE_OVERWRITE')
 path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
 fd,temp=tempfile.mkstemp(prefix='.walkforward-',dir=path.parent)
 try:
  with os.fdopen(fd,'w') as f:
   json.dump(obj,f,sort_keys=True,indent=2,allow_nan=False)
   f.write('\n');f.flush();os.fsync(f.fileno())
  os.chmod(temp,0o600);os.replace(temp,path)
 finally:
  if os.path.exists(temp):os.unlink(temp)

def self_test():
 """Lightweight invariants; no access to broker or full database."""
 p=[(i*300,100.,101.,99.,100.) for i in range(2100)]
 # When both SL and TP are touched, pessimistically price SL.
 p[91]=(91*300,100.,104.,97.,100.)
 x=stop_first(p,90,1,1.0)
 assert x and x[1]=='STOP' and x[0]<0
 y=stop_first(p,90,-1,1.0)
 assert y and y[1]=='STOP' and y[0]<0
 a=[(i*3600,100.,101.,99.,100.+.01*i) for i in range(45)]
 _,h1ts=indicator_rows(a,H1)
 assert bisect.bisect_right(h1ts,42*3600)-1==41
 _,_,gaps=prepare(p,a)
 assert gaps[-1]==0
 p[100]=(100*300+300,100.,101.,99.,100.)
 _,_,gg=prepare(p,a)
 assert gg[100]>gg[99]
 m=summarize([(300,18.,'TARGET',1),(86400,18.,'TARGET',1)])
 assert m['distinct_utc_days']==2 and m['net10_mean_bps']==8.
 print('WALK_FORWARD_SELF_TEST_PASS stop_first both_sides h1_asof gap_detector daily_blocks',flush=True)

def main():
 parser=argparse.ArgumentParser()
 parser.add_argument('--db')
 parser.add_argument('--expected-sha256')
 parser.add_argument('--out')
 parser.add_argument('--self-test',action='store_true')
 a=parser.parse_args()
 self_test()
 if a.self_test:return
 if not all((a.db,a.expected_sha256,a.out)):parser.error('--db --expected-sha256 --out required')
 source=Path(a.db);target=Path(a.out)
 if not source.is_file() or source.is_symlink():raise ValueError('BROKER_DB_INVALID_PATH')
 with source.open('rb') as f:digest=hashlib.file_digest(f,'sha256').hexdigest()
 if digest!=a.expected_sha256:raise ValueError('BROKER_SOURCE_SHA256_MISMATCH')
 with sqlite3.connect('file:'+str(source)+'?mode=ro',uri=True,timeout=30) as c:
  c.execute('PRAGMA query_only=ON')
  if c.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise ValueError('BROKER_DB_QUICK_CHECK_FAILED')
  n=c.execute("select count(*) from candles where timeframe='M5' and symbol in (?,?,?,?,?)",SYMBOLS).fetchone()[0]
  if n<300000:raise ValueError('INSUFFICIENT_VERIFIED_BROKER_M5')
 results={}
 for sym in SYMBOLS:
  results[sym]=walk_symbol(source,sym)
 shortlist=[(sym,name) for sym,v in results.items() for name,entry in v['historical_segments'].items()
            if entry['historical_research_shortlist_only']]
 payload={'schema':EXPECTED_SCHEMA,'created_utc':dt.datetime.now(dt.timezone.utc).isoformat(),
  'dataset':str(source),'dataset_sha256':digest,'broker_native_completed_m5':n,
  'validated_price_source':'DERIV_DEMO_MT5_AUTHENTICATED_CLOSED_BAR_ARCHIVE',
  'model_library':list(RULES),'candidate_count':len(RULES)*len(SYMBOLS),
  'parameter_selection':'PREDECLARED_FIXED_RULES_NO_HOLDOUT_TUNING',
  'evaluation':'CHRONOLOGICAL_WALK_FORWARD_NO_FUTURE_FEATURES',
  'historical_research_exposed_before_this_RUN':True,
  'not_independent_prospective_holdout':True,
  'entry':'NEXT_M5_OPEN_AFTER_SIGNAL_CLOSE',
  'exit':f'STOP_FIRST_{STOP_ATR}ATR_SL_{TARGET_ATR}ATR_TP_OR_{HOLD}M5_TIMEOUT',
  'position_overlap_policy':'ONE_POSITION_PER_MODEL_SYMBOL_WITH_13_BAR_COOLDOWN',
  'familywise_dayblock_z':DAY_Z,'stress_costs_bps':list(COSTS),
  'costs_are_hypothetical_not_verified_request_to_fill':True,
  'model_promotion_authority':False,'no_broker_or_client_state_modified':True,
  'new_broker_orders':0,'historical_research_shortlist':shortlist,
  'models_approved_for_execution':0,'symbols':results}
 atomic(target,payload)
 print('WALK_FORWARD_COMPLETE','strategies',len(RULES),'symbols',len(SYMBOLS),
       'model_symbol_tests',len(RULES)*len(SYMBOLS),'shortlisted',len(shortlist),
       'broker_orders',0,'report',target,flush=True)

if __name__=='__main__':main()
