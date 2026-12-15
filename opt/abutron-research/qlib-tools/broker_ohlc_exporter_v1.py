#!/usr/bin/python3
"""Prepare audited DAILY OHLC CSV handoff for future isolated RD-Agent(Q) + Qlib.
Never runs RD-Agent, writes trading signals, invents volume or modifies source.
"""
from __future__ import annotations
import csv,datetime as dt,hashlib,json,math,os,re,sqlite3,tempfile
from pathlib import Path

DERIV=Path('/var/lib/apex/precision-history/closed-candles.sqlite3')
FP=Path('/var/lib/abutron-quant-first/dual-broker/fp-immutable-native-candles.sqlite3')
ATTEST=Path('/var/lib/abutron-quant-first/dual-broker/latest.json')
DEFAULT=Path('/var/lib/abutron-quant-first/rdagent-handoff')
DERIV_SYMBOLS=('Volatility 25 Index.0','Volatility 50 Index.0','Volatility 75 Index.0')
def ro(p):
 if p.is_symlink() or not p.is_file():raise ValueError('SOURCE_UNAVAILABLE')
 if p==DERIV:
  wal=Path(str(p)+'-wal')
  if wal.exists() and wal.stat().st_size:
   raise ValueError('DERIV_DATA_NOT_CHECKPOINTED')
  uri='file:'+str(p)+'?mode=ro&immutable=1'
 else:uri='file:'+str(p)+'?mode=ro'
 db=sqlite3.connect(uri,uri=True,timeout=6);db.execute('PRAGMA query_only=ON');return db
def validate(row,previous,broker):
 if broker=='Deriv':
  time_v,o,hi,lo,cl=row
  date=dt.datetime.fromtimestamp(time_v,dt.timezone.utc).date()
 else:
  time_v,o,hi,lo,cl,raw,actual=row
  if (not isinstance(raw,int) or not isinstance(actual,str) or not actual
      or not -14*3600<=raw-time_v<=14*3600 or raw%86400!=0):
   raise ValueError('BROKER_DAILY_TIME_INVALID')
  date=dt.datetime.fromtimestamp(raw,dt.timezone.utc).date()
 if type(time_v) is not int or time_v<=previous or time_v>dt.datetime.now(dt.timezone.utc).timestamp()-86400:
  raise ValueError('BROKER_D1_TIME_NOT_COMPLETED')
 vals=(o,hi,lo,cl)
 if not all(type(x) in (int,float) and math.isfinite(x) and x>0 for x in vals):
  raise ValueError('BROKER_D1_INVALID_OHLC')
 if not lo<=min(o,cl)<=max(o,cl)<=hi:
  raise ValueError('BROKER_D1_CANDLE_RANGE_INVALID')
 return date,(float(o),float(hi),float(lo),float(cl))
def source():
 att=json.loads(ATTEST.read_text())
 if (att.get('schema')!='abutron.apex.dualbroker.history_research.readonly.v1'
     or att.get('orders_enabled') is not False
     or att.get('execution_authorized') is not False):
  raise ValueError('BROKER_HISTORY_ATTESTATION_INVALID')
 fps=att.get('brokers',{}).get('FP Markets',{}).get('accounts',[])
 if len(fps)!=2 or len({x.get('account_fingerprint') for x in fps})!=2:
  raise ValueError('FP_ACCOUNT_ISOLATION_INVALID')
 data=[]
 with ro(DERIV) as conn:
  if conn.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise ValueError('DERIV_DB_CORRUPT')
  for symbol in DERIV_SYMBOLS:
   rows=conn.execute("""SELECT start_time_utc,open,high,low,close FROM candles
     WHERE symbol=? AND timeframe='D1' ORDER BY start_time_utc""",(symbol,)).fetchall()
   name='DERIV_'+symbol.replace('Volatility ','V').replace(' Index.0','').replace(' ','_')
   data.append((name,'Deriv',None,symbol,rows))
 with ro(FP) as conn:
  if conn.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise ValueError('FP_DB_CORRUPT')
  for a in fps:
   fingerprint=a['account_fingerprint']
   if not re.fullmatch('[0-9a-f]{24}',fingerprint):raise ValueError('FP_FINGERPRINT_INVALID')
   symbols=conn.execute("""SELECT symbol FROM fp_candles
      WHERE account_fingerprint=? AND timeframe='D1'
      GROUP BY symbol ORDER BY symbol""",(fingerprint,)).fetchall()
   if len(symbols)!=13:raise ValueError('FP_SYMBOLS_NOT_13')
   for (symbol,) in symbols:
    if not re.fullmatch('[A-Z0-9_]{3,20}',symbol):raise ValueError('FP_UNTRUSTED_SYMBOL')
    rows=conn.execute("""SELECT start_time_utc,open,high,low,close,broker_time_raw,actual
       FROM fp_candles WHERE account_fingerprint=? AND symbol=? AND timeframe='D1'
       ORDER BY start_time_utc""",(fingerprint,symbol)).fetchall()
    if len({r[-1] for r in rows})!=1:raise ValueError('FP_MAPPING_CHANGED_WITHIN_SERIES')
    data.append(('FP_'+fingerprint[:8]+'_'+symbol,'FP Markets',fingerprint,symbol,rows))
 if len(data)!=29 or len({x[0] for x in data})!=29:
  raise ValueError('BROKER_HISTORICAL_UNIVERSE_MISMATCH')
 return data
def run(out=DEFAULT):
 data=source()
 if out.is_symlink():raise ValueError('UNTRUSTED_OUTPUT')
 out.mkdir(parents=True,exist_ok=True,mode=0o750)
 detail=[]
 for instrument,broker,fp,sym,rows in data:
  if len(rows)<65:raise ValueError('DAILY_OBSERVATIONS_TOO_SHORT')
  prev=-1;entries=[];date_seen=set()
  for raw in rows:
   day,price=validate(raw,prev,broker)
   if day in date_seen:raise ValueError('DUPLICATE_BROKER_SESSION')
   date_seen.add(day)
   entries.append((day.isoformat(),instrument,*price))
   prev=raw[0]
  if any(entries[i][0]>=entries[i+1][0] for i in range(len(entries)-1)):
   raise ValueError('UNORDERED_BROKER_SESSIONS')
  p=out/(instrument+'.csv')
  if p.is_symlink():raise ValueError('CSV_PATH_NOT_OWNED')
  fd,tmp=tempfile.mkstemp(prefix='.'+instrument+'-',dir=str(out))
  try:
   with os.fdopen(fd,'w',newline='') as file:
    writer=csv.writer(file)
    writer.writerow(('datetime','instrument','open','high','low','close'))
    writer.writerows(entries)
    file.flush();os.fsync(file.fileno())
   os.chmod(tmp,0o640)
   os.replace(tmp,p)
  finally:
   if os.path.exists(tmp):os.unlink(tmp)
  blob=p.read_bytes()
  detail.append({'instrument':instrument,'broker':broker,
    'account_fingerprint':fp,'broker_symbol':sym,'rows':len(entries),
    'first_day':entries[0][0],'last_day':entries[-1][0],
    'sha256':hashlib.sha256(blob).hexdigest()})
 report={'schema':'abutron.apex.rdagent.qlib.daily_ohlc_handoff.v1',
  'generated_utc':dt.datetime.now(dt.timezone.utc).isoformat(),
  'source':'ABUTRON AUTHENTICATED BROKER DATA SNAPSHOT',
  'rdagent_source_revision':'484776c211e4fbbeef03e0ec00d6bbee7362a4f4',
  'format':'One CSV per instrument / broker-owner, Qlib-import candidate only',
  'columns':['datetime','instrument','open','high','low','close'],
  'symbols':len(detail),'deriv_series':3,'fp_account_series':26,
  'native_source_price_only':True,'volume_feature_present':False,
  'fp_2_accounts_share_market_feed_not_independent_samples':True,
  'market_broker_fees_verified':False,'historical_fill_slippage_verified':False,
  'Qlib_binary_provider_created':False,'RD_Agent_quant_loop_installed':False,
  'RD_Agent_autonomous_factor_discovery_enabled':False,
  'models_tested_or_promoted':0,'strategies_certified':False,
  'orders_enabled':False,'execution_authorized':False,
  'source_trajectories':detail}
 if not all(x['rows']>=252 for x in detail):
  report['sufficient_history_for_annual_holdout']=False
  report['research_promotion_status']='BLOCKED_INSUFFICIENT_DAILY_DATA_AND_BROKER_COSTS'
 else:
  report['sufficient_history_for_annual_holdout']=None
  report['research_promotion_status']='REQUIRES_SEPARATE_SANDBOX_AND_COST_VALIDATION'
 p=out/'manifest.json'
 if p.is_symlink():raise ValueError('MANIFEST_PATH_UNTRUSTED')
 fd,tmp=tempfile.mkstemp(prefix='.manifest-',dir=str(out))
 try:
  with os.fdopen(fd,'w') as file:
   json.dump(report,file,sort_keys=True,indent=2,allow_nan=False)
   file.flush();os.fsync(file.fileno())
  os.chmod(tmp,0o640);os.replace(tmp,p)
 finally:
  if os.path.exists(tmp):os.unlink(tmp)
 return report
if __name__=='__main__':
 r=run()
 print(json.dumps({'csv_series':r['symbols'],'deriv':r['deriv_series'],'fp':r['fp_account_series'],
    'total_days':sum(x['rows'] for x in r['source_trajectories']),
    'RD_Agent_autonomous':False,'orders_enabled':False,
    'research_promotion_status':r['research_promotion_status']},sort_keys=True))
