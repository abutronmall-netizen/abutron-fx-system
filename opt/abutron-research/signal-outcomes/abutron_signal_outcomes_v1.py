#!/usr/bin/python3
"""ABUTRON APEX: broker-native 3x M5 future outcome monitor. READ ONLY TO TRADING.
Never creates orders, trades, signals, credentials, broker sync or permissions.
Research outcome != executed-trade net P/L; cost stress is hypothetical.
"""
from __future__ import annotations
from collections import Counter
from datetime import datetime,timezone
from pathlib import Path
import hashlib,json,math,os,sqlite3,stat,tempfile,time

ROOT=Path(os.environ.get('ABUTRON_SIGNAL_OUTCOMES_OUT',
  '/var/lib/abutron-quant-first/signal-outcomes'))
DECISIONS=Path('/var/lib/abutron-quant-first/signal-attribution/decision-events.sqlite3')
DERIV=Path('/var/lib/apex/precision-history/closed-candles.sqlite3')
FP=Path('/var/lib/abutron-quant-first/dual-broker/fp-immutable-native-candles.sqlite3')
CRM=Path('/var/lib/apex-signup/accounts.sqlite3')
DERIV_DEALS=Path('/var/lib/apex-broker-deal-evidence/verified_trades.sqlite3')
DERIV_PROOF=Path('/var/lib/apex-broker-deal-evidence/latest.json')
FP_HISTORY=Path('/var/lib/apex/operator-live/fp-native-history.json')
HORIZON=3
BAR=300
SCHEMA='abutron.apex.signal.outcomes.research.v1'
SCENARIO_COST_BPS=(5.0,10.0,20.0)
def utc():return datetime.now(timezone.utc).isoformat()
def safe_float(v):
 if type(v) not in (int,float) or not math.isfinite(v):raise ValueError('NONFINITE_BROKER_PRICE')
 return float(v)
def ro(path):
 if path.is_symlink() or not path.is_file():raise ValueError('SOURCE_FILE_UNAVAILABLE')
 if path==DERIV:
  # The native Deriv writer owns a 0750 apexagent directory. We must never
  # alter permissions or ask the outcome service for filesystem write caps.
  # Only read the checkpointed base file while its SQLite WAL is empty.
  wal=Path(str(path)+'-wal')
  if wal.is_file() and wal.stat().st_size>0:
   raise ValueError('DERIV_NATIVE_WAL_UNCHECKPOINTED_WAIT')
  uri='file:'+str(path)+'?mode=ro&immutable=1'
 else:
  uri='file:'+str(path)+'?mode=ro'
 c=sqlite3.connect(uri,uri=True,timeout=8)
 c.execute('PRAGMA query_only=ON')
 return c
def fp_account_fingerprint():
 """Pin the already independently attested FP DEMO ••••0512 research account.

 Never inspect protected CRM credentials. Account relinking to a different
 connection requires a new evidence-reviewed release; no silent reassignment.
 """
 pinned='fc73ca0a6e2a82dfb125ab54'
 rpath=Path('/var/lib/abutron-quant-first/dual-broker/latest.json')
 if rpath.is_symlink() or not rpath.is_file():
  raise ValueError('DUAL_BROKER_RESEARCH_PROOF_MISSING')
 report=json.loads(rpath.read_text())
 if (report.get('schema')!='abutron.apex.dualbroker.history_research.readonly.v1'
     or report.get('orders_enabled') is not False
     or report.get('execution_authorized') is not False):
  raise ValueError('DUAL_BROKER_RESEARCH_PROOF_INVALID')
 fps=report.get('brokers',{}).get('FP Markets',{}).get('accounts',[])
 if (len(fps)!=2 or len({x.get('account_fingerprint') for x in fps})!=2
     or pinned not in {x.get('account_fingerprint') for x in fps}):
  raise ValueError('ORIGINAL_FP_OWNER_FINGERPRINT_NOT_ATTESTED')
 source=json.loads(FP_HISTORY.read_text())
 if (source.get('schema')!='abutron.fpmarkets.native.account_history.readonly.v1'
     or source.get('account_masked')!='••••0512'
     or source.get('broker')!='FP Markets'
     or source.get('environment')!='DEMO'):
  raise ValueError('FP_OWNER_BROKER_HISTORY_MISMATCH')
 return pinned
def observed_epoch(value):
 obj=datetime.fromisoformat(str(value).replace('Z','+00:00'))
 if obj.tzinfo is None:raise ValueError('SIGNAL_OBSERVATION_TIMEZONE_MISSING')
 return obj.timestamp()

def prioritize_category(category):
 return {'AI_AGREED_UNOCCUPIED_RESEARCH_SIGNAL':6,
         'AI_AGREED_ALREADY_HELD':5,
         'AWAITING_OR_REJECTED_BY_AI':2,
         'REVIEW_CANDLE_MISMATCH':1}.get(category,3)

def dedupe_events(rows):
 """Never double-count the same broker/symbol/M5/side across AI review revisions."""
 chosen={}
 for row in rows:
  broker,symbol,bar,side,category,observed=row
  if type(bar) is not int or side not in ('BUY','SELL'):
   raise ValueError('BAD_RESEARCH_EVENT')
  ts=observed_epoch(observed)
  if ts < bar+BAR-20:raise ValueError('SIGNAL_OBSERVED_BEFORE_CANDLE_CLOSED')
  key=(broker,symbol,bar,side)
  previous=chosen.get(key)
  if (previous is None or prioritize_category(category)>prioritize_category(previous[4])
      or (prioritize_category(category)==prioritize_category(previous[4])
          and ts<observed_epoch(previous[5]))):
   chosen[key]=row
 return [chosen[k] for k in sorted(chosen)]

def events(now):
 with ro(DECISIONS) as c:
  if c.execute('PRAGMA quick_check').fetchone()[0]!='ok':
   raise ValueError('RESEARCH_DECISION_JOURNAL_CORRUPT')
  total=c.execute('SELECT count(*) FROM decisions').fetchone()[0]
  rows=c.execute("""SELECT broker,symbol,closed_m5_utc,side,category,first_observed_utc
       FROM decisions WHERE side IN ('BUY','SELL')
         AND closed_m5_utc BETWEEN ? AND ? ORDER BY closed_m5_utc,broker,symbol
         LIMIT 10000""",(int(now)-30*86400,int(now))).fetchall()
 return total,dedupe_events(rows),len(rows)
def validate_candle(row,t,broker):
 if broker=='Deriv':
  otime,op,hi,lo,cl=row
 else:
  otime,op,hi,lo,cl,raw,actual=row
  if (not isinstance(raw,int) or not isinstance(actual,str)
      or not actual or not -14*3600<=raw-otime<=14*3600
      or raw%300!=0):
   raise ValueError('FP_NATIVE_BAR_ALIAS_OR_CLOCK_UNVERIFIED')
 if type(otime) is not int or otime!=t or otime%BAR!=0:
  raise ValueError('MISSING_OR_MISALIGNED_CLOSED_BARS')
 op,hi,lo,cl=[safe_float(x) for x in (op,hi,lo,cl)]
 if op<=0 or lo<=0 or not lo<=min(op,cl)<=max(op,cl)<=hi:
  raise ValueError('BROKER_OHLC_INVALID')
 return op,hi,lo,cl
def get_ohlc(broker,account_fp,symbol,t,deriv_db,fp_db):
 start=t
 end=t+BAR*HORIZON
 if broker=='Deriv':
  rows=deriv_db.execute("""SELECT start_time_utc,open,high,low,close FROM candles
    WHERE timeframe='M5' AND symbol=? AND start_time_utc BETWEEN ? AND ?
    ORDER BY start_time_utc""",(symbol,start,end)).fetchall()
 elif broker=='FP Markets':
  rows=fp_db.execute("""SELECT start_time_utc,open,high,low,close,broker_time_raw,actual
    FROM fp_candles WHERE account_fingerprint=? AND timeframe='M5' AND
    symbol=? AND start_time_utc BETWEEN ? AND ? ORDER BY start_time_utc""",
    (account_fp,symbol,start,end)).fetchall()
 else:raise ValueError('UNKNOWN_BROKER')
 if len(rows)<HORIZON+1:return None
 if len(rows)!=HORIZON+1:raise ValueError('DUPLICATED_NATIVE_CANDLES')
 candles=[validate_candle(r,t+i*BAR,broker) for i,r in enumerate(rows)]
 if broker=='FP Markets' and len({r[-1] for r in rows})!=1:
  raise ValueError('FP_SYMBOL_ALIAS_CHANGED_WITHIN_HORIZON')
 return candles
def observed_spread(fp_db,fp_id,symbol,entry_time,entry_price):
 row=fp_db.execute("""SELECT observed_utc,spread_price FROM fp_quotes
      WHERE account_fingerprint=? AND symbol=? AND
      observed_utc BETWEEN ? AND ?
      ORDER BY abs(observed_utc - ?) LIMIT 1""",
      (fp_id,symbol,entry_time-150,entry_time+150,entry_time)).fetchone()
 if row is None:return None
 stamp,spread=row
 spread=safe_float(spread)
 if spread<0:raise ValueError('NEGATIVE_QUOTE_SPREAD')
 return {'bps':round(spread/entry_price*10000,5),
         'sample_age_seconds':abs(int(stamp)-int(entry_time)),
         'exact_fill_spread_verified':False}
def compute_outcome(row,account_fp,now,deriv_db,fp_db):
 broker,symbol,t,side,reason,observed=row
 if broker not in ('Deriv','FP Markets') or side not in ('BUY','SELL'):
  raise ValueError('UNAUTHORIZED_RESEARCH_EVENT')
 if type(t) is not int or t>now or t<=0 or t%BAR!=0:
  raise ValueError('INVALID_EVENT_BAR_TIME')
 if not isinstance(symbol,str) or len(symbol)>90 or not symbol or len(reason)>110:
  raise ValueError('INVALID_SYMBOL_OR_REASON')
 # AI review and scanner publication can occur AFTER next-bar open.
 # Select the first full M5 bar open not preceding observed evidence.
 seen_at=observed_epoch(observed)
 if seen_at<t+BAR-20:
  raise ValueError('SIGNAL_OBSERVED_BEFORE_CANDLE_CLOSED')
 entry_time=max(t+BAR,math.ceil((seen_at-1e-9)/BAR)*BAR)
 if entry_time>t+BAR*4:
  # Research signal arrived too late to be considered an entry model.
  return None
 if now<entry_time+HORIZON*BAR:return None
 candles=get_ohlc(broker,account_fp,symbol,entry_time-BAR,deriv_db,fp_db)
 if candles is None:return None
 entry=candles[1][0]
 exit_price=candles[HORIZON][3]
 change=(exit_price-entry)/entry*10000
 bps=change*(1 if side=='BUY' else -1)
 # Not broker fills: no stop/target simulation and no historical fill-level costs.
 spread=observed_spread(fp_db,account_fp,symbol,entry_time,entry) if broker=='FP Markets' else None
 return (broker,account_fp or '',symbol,t,side,reason,HORIZON,
         entry_time,round(entry,10),entry_time+HORIZON*BAR,
         round(exit_price,10),round(bps,6),
         json.dumps({str(int(v)):round(bps-v,6) for v in SCENARIO_COST_BPS},
                    sort_keys=True,separators=(',',':')),
         spread['bps'] if spread is not None else None,
         spread['sample_age_seconds'] if spread is not None else None,
         utc())
def validate_deriv_deals():
 with ro(DERIV_DEALS) as db:
  if db.execute('PRAGMA quick_check').fetchone()[0]!='ok':
   raise ValueError('AUTHENTICATED_DEAL_DB_INTEGRITY_FAILED')
  counts=db.execute("""SELECT count(*),count(DISTINCT account_suffix),
       sum(gross_profit_usd),sum(commission_usd),sum(fee_usd),
       sum(swap_usd),sum(deal_component_net_usd),
       sum(case when deal_component_net_usd>0 then 1 else 0 end),
       sum(case when deal_component_net_usd<0 then 1 else 0 end),
       sum(case when deal_component_net_usd=0 then 1 else 0 end)
       FROM broker_closed_trades""").fetchone()
  mismatch=db.execute("""SELECT max(abs(coalesce(gross_profit_usd,0)+
       coalesce(commission_usd,0)+coalesce(fee_usd,0)+
       coalesce(swap_usd,0)-coalesce(deal_component_net_usd,0)))
       FROM broker_closed_trades""").fetchone()[0]
 if counts[0]==0 or mismatch is None or mismatch>0.011:
  raise ValueError('DERIV_DEAL_COMPONENT_RECONCILIATION_FAILED')
 proof=json.loads(DERIV_PROOF.read_text())
 if proof.get('schema')!='abutron.apex.deriv_demo.authenticated_deal_history.v1':
  raise ValueError('DERIV_VERIFIED_DEAL_PROOF_MISSING')
 if proof.get('closed_broker_positions_verified_total')!=counts[0]:
  raise ValueError('DERIV_LATEST_PROOF_ROWCOUNT_MISMATCH')
 if abs(float(proof.get('broker_deal_component_net_usd_total'))-float(counts[6]))>0.011:
  raise ValueError('DERIV_LATEST_PROOF_CASHFLOW_MISMATCH')
 return {'closed_broker_positions_in_historical_import':counts[0],
  'accounts_in_historical_import':counts[1],
  'gross_profit_usd':round(counts[2],2),
  'commission_usd':round(counts[3],2),
  'fee_usd':round(counts[4],2),
  'swap_usd':round(counts[5],2),
  'deal_component_cashflow_usd':round(counts[6],2),
  'positive_positions':counts[7],'negative_positions':counts[8],
  'flat_positions':counts[9],
  'current_session_export_complete':False,
  'nontrade_account_charges_verified':False,
  'net_strategy_profitability_certified':False}
def fp_deal_summary(now):
 statv=FP_HISTORY.stat()
 if not -15<=now-statv.st_mtime<=180:
  return {'status':'CURRENT_BROKER_EXPORT_STALE','trade_deal_cashflow_verified':False}
 d=json.loads(FP_HISTORY.read_text())
 if (d.get('schema')!='abutron.fpmarkets.native.account_history.readonly.v1'
   or d.get('broker')!='FP Markets' or d.get('environment')!='DEMO'
   or d.get('account_masked')!='••••0512'
   or d.get('history_complete_within_selected_window') is not True
   or d.get('account_currency')!='USD'
   or d.get('execution_enabled') is not False
   or d.get('orders_submitted_by_exporter')!=0):
  raise ValueError('FP_DEAL_PROOF_UNVERIFIED')
 n=d.get('trade_deals_count');m=d.get('closing_deals_count')
 if type(n) is not int or type(m) is not int or n<0 or m<0 or m>n:
  raise ValueError('FP_BROKER_DEAL_COUNTS_INVALID')
 return {'status':'RECENT_BROKER_90_DAY_DEAL_CASHFLOW',
   'account_masked':'••••0512','trade_deals':n,'closing_deals':m,
   'deal_component_cashflow_usd':round(safe_float(d['total_trade_deal_cashflow_usd']),2),
   'closing_deal_component_cashflow_usd':round(safe_float(d['closing_deal_cashflow_usd']),2),
   'broker_history_window_days':d['history_window_days'],
   'current_broker_export_verified':True,
   'full_account_statement_verified':False,
   'net_strategy_profitability_certified':False}
def prepare(db):
 db.execute('PRAGMA busy_timeout=8000')
 db.execute('PRAGMA journal_mode=WAL')
 db.execute('PRAGMA synchronous=FULL')
 db.execute('''CREATE TABLE IF NOT EXISTS outcomes (
  broker TEXT NOT NULL, account_fingerprint TEXT NOT NULL,
  symbol TEXT NOT NULL, decision_bar_utc INTEGER NOT NULL, side TEXT NOT NULL,
  decision_category TEXT NOT NULL, horizon_bars INTEGER NOT NULL,
  theoretical_entry_bar_utc INTEGER NOT NULL, theoretical_entry_price REAL NOT NULL,
  theoretical_exit_close_utc INTEGER NOT NULL, theoretical_exit_close REAL NOT NULL,
  gross_directional_bps REAL NOT NULL, hypothetical_cost_scenarios_json TEXT NOT NULL,
  observed_nearby_spread_bps REAL, observed_spread_sample_age_s INTEGER,
  first_evaluated_utc TEXT NOT NULL,
  PRIMARY KEY (broker,account_fingerprint,symbol,decision_bar_utc,side,decision_category,horizon_bars)
  ) WITHOUT ROWID''')
def main(out=ROOT,now=None):
 now=time.time() if now is None else now
 if out.is_symlink() or out.exists() and not out.is_dir():
  raise ValueError('INVALID_RESEARCH_OUTPUT_DIRECTORY')
 out.mkdir(parents=True,exist_ok=True,mode=0o750)
 fp_id=fp_account_fingerprint()
 total,signals,raw_directional_events=events(now)
 with ro(DERIV) as dc,ro(FP) as fc:
  if dc.execute('PRAGMA quick_check').fetchone()[0]!='ok' or fc.execute('PRAGMA quick_check').fetchone()[0]!='ok':
   raise ValueError('NATIVE_MARKET_HISTORY_CORRUPT')
  outcomes=[];pending=Counter()
  for row in signals:
   result=compute_outcome(row,fp_id if row[0]=='FP Markets' else '',now,dc,fc)
   if result is None:
    pending[row[0]]+=1
   else:
    outcomes.append(result)
 broker_evidence={'Deriv':validate_deriv_deals(),'FP Markets':fp_deal_summary(now)}
 path=out/'signal-outcomes.sqlite3'
 if path.is_symlink():raise ValueError('UNSAFE_RESEARCH_OUTCOME_DB_PATH')
 with sqlite3.connect(path,timeout=8,isolation_level=None) as db:
  prepare(db)
  db.execute('BEGIN IMMEDIATE')
  try:
   for item in outcomes:
    key=item[:7]
    old=db.execute('''SELECT theoretical_entry_bar_utc,theoretical_entry_price,
         theoretical_exit_close_utc,theoretical_exit_close,gross_directional_bps,
         hypothetical_cost_scenarios_json,observed_nearby_spread_bps
         FROM outcomes WHERE broker=? AND account_fingerprint=?
         AND symbol=? AND decision_bar_utc=? AND side=?
         AND decision_category=? AND horizon_bars=?''',key).fetchone()
    if old is not None:
     # Observed quote spread is a best-effort nearby SAMPLE, NOT immutable
     # broker fill data. Never overwrite an original research observation.
     if old[:6]!=item[7:13]:
      raise ValueError('IMMUTABLE_RESEARCH_OUTCOME_CONFLICT')
     continue
    db.execute('''INSERT INTO outcomes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',item)
   db.execute('COMMIT')
  except BaseException:
   db.execute('ROLLBACK')
   raise
  if db.execute('PRAGMA quick_check').fetchone()[0]!='ok':
   raise ValueError('OUTCOME_DB_INTEGRITY_FAILED')
  counts=db.execute('SELECT broker,count(*) FROM outcomes GROUP BY broker').fetchall()
  by_category=db.execute('SELECT broker,decision_category,count(*) FROM outcomes GROUP BY broker,decision_category').fetchall()
  winloss=db.execute('''SELECT broker,sum(gross_directional_bps>0),
       sum(gross_directional_bps<0),sum(gross_directional_bps=0)
       FROM outcomes GROUP BY broker''').fetchall()
 path.chmod(0o640)
 report={'schema':SCHEMA,'generated_at_utc':utc(),
  'mode':'HISTORICAL_SIGNAL_OUTCOME_RESEARCH_ONLY',
  'window_days':30,'horizon_completed_m5_bars':HORIZON,
  'entry_assumption':'FIRST_FULL_M5_OPEN_AFTER_SIGNAL_OBSERVATION_NOT_BEFORE_AI',
  'exit_assumption':'THIRD_M5_CLOSE_AFTER_THEORETICAL_ENTRY',
  'signal_journal_events_total':total,
  'directional_signal_events_30d':len(signals),
  'raw_directional_category_observations_30d':raw_directional_events,
  'duplicate_category_observations_suppressed':raw_directional_events-len(signals),
  'pending_directional_signals':dict(pending),
  'verified_m5_research_outcomes':dict(counts),
  'outcomes_by_decision_category':[{'broker':b,'category':ca,'count':n} for b,ca,n in by_category],
  'gross_directional_win_loss_counts':[{'broker':b,'positive':w,'negative':l,'flat':z} for b,w,l,z in winloss],
  'broker_deal_evidence':broker_evidence,
  'assumed_round_trip_friction_bps':list(SCENARIO_COST_BPS),
  'execution_costs_verified_for_signal_entries':False,
  'actual_orders_or_fills_inferred_from_bars':False,
  'actual_sl_tp_execution_simulated':False,'research_decision_outcome_not_live_strategy_pnl':True,
  'true_historical_broker_spread_at_exact_entry_verified':False,
  'strategies_promoted':0,'net_profitable_strategy_certified':False,
  'orders_enabled':False,'execution_authorized':False,
  'account_switches_modified':False,'positions_modified':False,'risk_settings_modified':False}
 target=out/'latest.json'
 if target.is_symlink():raise ValueError('UNSAFE_REPORT_PATH')
 fd,temp=tempfile.mkstemp(dir=str(out),prefix='.outcome-')
 try:
  with os.fdopen(fd,'w') as f:
   json.dump(report,f,sort_keys=True,indent=2,allow_nan=False)
   f.flush();os.fsync(f.fileno())
  os.chmod(temp,0o640);os.replace(temp,target)
 finally:
  if os.path.exists(temp):os.unlink(temp)
 return report
if __name__=='__main__':
 d=main()
 print(json.dumps({'status':d['mode'],'journal_events':d['signal_journal_events_total'],
   'signals':d['directional_signal_events_30d'],
   'outcome_counts':d['verified_m5_research_outcomes'],
   'pending':d['pending_directional_signals'],
   'deriv_closed_position_records':d['broker_deal_evidence']['Deriv']['closed_broker_positions_in_historical_import'],
   'fp_trading_deals':d['broker_deal_evidence']['FP Markets'].get('trade_deals'),
   'orders_enabled':False,'net_profitable_strategy_certified':False},
   sort_keys=True))
