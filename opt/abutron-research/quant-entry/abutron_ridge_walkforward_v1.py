#!/usr/bin/env python3
"""ABUTRON fixed-design causal ridge regression walk-forward, research only.

Pure standard-library research: never alters MT5, production coefficients, risk,
customer account, promotion allowlists, or broker order ledger.
"""
from __future__ import annotations
import argparse,datetime as dt,hashlib,json,math,os,tempfile
from pathlib import Path
import abutron_walkforward_models_v1 as base

DATA_SHA='8af12e28bacdceb59e073fa64bef243bdca4a08c8b5f7a28c32c6258e6d45913'
FEATURES=('intercept','momentum3_atr','momentum12_atr','ema9_distance_atr',
          'ema34_distance_atr','ema_cross_atr','rsi_centered',
          'wick_imbalance_atr','relative_volatility','h1_direction')
RIDGE_LAMBDA=50.
ENTRY_COST_STRESS_BPS=10.
TRAIN_STRIDE=13
MIN_TRAIN=400
MIN_TEST_TRADES=40
MAX_HOLD=12
WALK_FOLDS=(('walkforward_1',.50,.60),('walkforward_2',.60,.70),
            ('walkforward_3',.70,.80),('historically_inspected_terminal',.80,.995))
def clipped(x):return max(-4.,min(4.,x))
def feat(rows,ind,hdirs,i):
 c=rows[i][4]
 atr=max(ind[i][2],1e-12)
 o,h,l=rows[i][1:4]
 prev3=rows[i-3][4]
 prev12=rows[i-12][4]
 e9,e34,atrv,slow,rsi=ind[i]
 return (1.,
  clipped((c-prev3)/atr),clipped((c-prev12)/atr),
  clipped((c-e9)/atr),clipped((c-e34)/atr),
  clipped((e9-e34)/atr),clipped((rsi-50.)/25.),
  clipped(((min(o,c)-l)-(h-max(o,c)))/atr),
  clipped(atr/max(slow,1e-12)-1.),
  float(hdirs[i]))
def label(rows,i):
 # Future entry first OPEN after signal close; label after 12 completed bars.
 start=rows[i+1][1]
 end=rows[i+MAX_HOLD][4]
 return 10000*math.log(end/start)
def solve_ridge(xx,xy,ridge):
 n=len(xy)
 augmented=[list(xx[i])+[xy[i]] for i in range(n)]
 for i in range(1,n):augmented[i][i]+=ridge
 for i in range(n):
  j=max(range(i,n),key=lambda k:abs(augmented[k][i]))
  augmented[i],augmented[j]=augmented[j],augmented[i]
  scale=augmented[i][i]
  if abs(scale)<1e-12:raise ValueError('RIDGE_SINGULAR_DESIGN')
  for k in range(i,n+1):augmented[i][k]/=scale
  for j in range(n):
   if j==i:continue
   v=augmented[j][i]
   for k in range(i,n+1):augmented[j][k]-=v*augmented[i][k]
 return [augmented[i][n] for i in range(n)]
def train(rows,ind,hdirs,gaps,low,high):
 # Embargo: do not permit training outcome to reach the evaluation period.
 limit=high-MAX_HOLD-1
 n=len(FEATURES)
 xx=[[0.]*n for _ in range(n)]
 xy=[0.]*n
 count=0
 for i in range(max(85,low),limit,TRAIN_STRIDE):
  if gaps[i+MAX_HOLD]-gaps[i-85]:continue
  x=feat(rows,ind,hdirs,i)
  y=label(rows,i)
  if any(not math.isfinite(q) for q in (y,*x)):continue
  count+=1
  for j in range(n):
   xy[j]+=x[j]*y
   for k in range(n):xx[j][k]+=x[j]*x[k]
 if count<MIN_TRAIN:raise ValueError('INSUFFICIENT_WALK_FORWARD_TRAINING')
 return solve_ridge(xx,xy,RIDGE_LAMBDA),count

def score(rows,ind,hdirs,gaps,coeffs,low,high):
 trades=[]
 last=-100
 n_all=0
 n_signals=0
 forecasts=[]
 for i in range(max(85,low),min(len(rows)-MAX_HOLD-1,high)):
  if i-last<MAX_HOLD+1:continue
  if gaps[i+MAX_HOLD]-gaps[i-85]:continue
  x=feat(rows,ind,hdirs,i)
  pred=sum(x[j]*coeffs[j] for j in range(len(FEATURES)))
  n_all+=1
  if not math.isfinite(pred):raise ValueError('NONFINITE_PREDICTION')
  if abs(pred)<ENTRY_COST_STRESS_BPS:continue
  side=1 if pred>0 else -1
  # Frozen conservative regime/overextension veto, no data past this bar.
  if hdirs[i]!=side or abs(rows[i][4]-ind[i][0])>1.0*ind[i][2]:continue
  n_signals+=1
  outcome=base.stop_first(rows,i,side,ind[i][2])
  if outcome is None:continue
  gross,reason=outcome
  trades.append((rows[i][0],round(gross,8),reason,side))
  forecasts.append(round(pred,5))
  last=i
 stats=base.summarize(trades)
 stats.update({'forecast_signals_after_cost_and_regime':n_signals,
               'eligible_bars_evaluated':n_all,
               'median_predicted_magnitude_bps':round(sorted(map(abs,forecasts))[len(forecasts)//2],4) if forecasts else None,
               'cost_veto_min_expected_abs_bps':ENTRY_COST_STRESS_BPS,
               'research_promotion':False,'new_broker_orders':0})
 return stats

def main():
 p=argparse.ArgumentParser()
 p.add_argument('--db');p.add_argument('--out');p.add_argument('--expected-sha256',default=DATA_SHA)
 p.add_argument('--self-test',action='store_true')
 a=p.parse_args()
 # Deterministic test for solver, no future features, and overlapping training purge.
 coeff=solve_ridge([[2.,1.],[1.,2.]],[5.,5.],.1)
 assert all(math.isfinite(v) for v in coeff)
 assert abs(2*coeff[0]+coeff[1]-5)<1e-7 and abs(coeff[0]+2.1*coeff[1]-5)<1e-7
 assert TRAIN_STRIDE>=MAX_HOLD+1
 assert len(FEATURES)==10
 print('RIDGE_WALKFORWARD_SELF_TEST_PASS fixed_features_solver_embargo_independent_sampling',flush=True)
 if a.self_test:return
 if not a.db or not a.out:p.error('--db --out required')
 source=Path(a.db)
 if not source.is_file() or source.is_symlink():raise ValueError('BROKER_DB_MISSING_OR_SYMLINK')
 with source.open('rb') as f:digest=hashlib.file_digest(f,'sha256').hexdigest()
 if digest!=a.expected_sha256:raise ValueError('HISTORICAL_SOURCE_CHANGED')
 results={}
 for sym in base.SYMBOLS:
  rows=base.read_candles(source,sym,'M5')
  h1=base.read_candles(source,sym,'H1')
  indicators,hdirs,gaps=base.prepare(rows,h1)
  parts={}
  n=len(rows)
  for name,start,end in WALK_FOLDS:
   eval_low=int(n*start)
   eval_hi=int(n*end)
   train_hi=eval_low-MAX_HOLD-1
   train_low=int(n*.10)
   weights,count=train(rows,indicators,hdirs,gaps,train_low,train_hi)
   perf=score(rows,indicators,hdirs,gaps,weights,eval_low,eval_hi)
   weightsha=hashlib.sha256(json.dumps(weights,separators=(',',':')).encode()).hexdigest()
   parts[name]={**perf,'train_observations':count,
                'train_first_signal_m5_utc':base.iso(rows[train_low][0]),
                'train_last_input_m5_utc':base.iso(rows[train_hi][0]),
                'test_first_signal_m5_utc':base.iso(rows[eval_low][0]),
                'test_last_signal_m5_utc':base.iso(rows[eval_hi-1][0]),
                'frozen_fold_coefficients_sha256':weightsha,
                'weights_frozen_before_evaluation':True}
   print('RIDGE_WALK',sym,name,'train',count,'qualified',perf['trades'],
      'net10',perf['net10_mean_bps'],'conservative_lower',perf['net10_familywise_dayblock_lower95_bps'],
      flush=True)
  research_pass=all(parts[k]['trades']>=MIN_TEST_TRADES
      and isinstance(parts[k]['net10_familywise_dayblock_lower95_bps'],(int,float))
      and parts[k]['net10_familywise_dayblock_lower95_bps']>0
      for k in ('walkforward_1','walkforward_2','walkforward_3','historically_inspected_terminal'))
  results[sym]={'folds':parts,'historical_research_criteria_met':research_pass,
                'model_automatically_approved':False}
 short=[s for s,v in results.items() if v['historical_research_criteria_met']]
 out={'schema':'abutron.quant.ridge_cost_hold_walkforward.v1',
     'created_utc':dt.datetime.now(dt.timezone.utc).isoformat(),
     'source_sha256':digest,
     'method':'CAUSAL_FIXED_FEATURE_RIDGE_REGRESSION_WITH_PURGED_EXPANDING_TRAINING_AND_COST_BASED_HOLD',
     'features':list(FEATURES),'ridge_lambda':RIDGE_LAMBDA,'train_stride':TRAIN_STRIDE,
     'future_label_exit':'next_open_to_12th_bar_close_no_future_features',
     'entry_exit_evaluation':'NEXT_M5_OPEN_STOP_FIRST_1.2ATR_1.8ATR_12M5_TIMEOUT',
     'no_calendar_wait_added':True,'broker_slippage_unverified':True,
     'net_trade_costs_hypothetical_bps':[5,10,20],
     'historical_data_previously_inspected':True,
     'independent_future_prospective_trades':0,
     'automatic_execution_authority':False,'actual_orders_submitted':0,
     'historical_research_shortlist':short,'models_approved_for_trading':0,
     'symbols':results}
 base.atomic(Path(a.out),out)
 print('RIDGE_WALKFORWARD_COMPLETE',len(results),'models historical_shortlist',len(short),'orders',0,'out',a.out,flush=True)
if __name__=='__main__':main()
