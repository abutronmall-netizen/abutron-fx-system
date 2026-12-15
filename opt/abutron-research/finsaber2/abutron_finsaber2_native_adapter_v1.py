#!/usr/bin/python3
"""ABUTRON broker-native FINSABER-2 adapter. HISTORICAL SIMULATION ONLY.
Deriv native D1 source + each FP Markets DEMO account's independently attested D1 source.
Price data only, no invented volume, no broker trading, no quant promotion.
"""
from __future__ import annotations
import datetime as dt
import json
import math
import os
import sqlite3
import stat
import time
from pathlib import Path

from finsaber import FINSABERBt, FinsaberDataset
from finsaber.strategy.timing.base_strategy import BaseStrategy
import backtrader as bt

DUAL = Path('/var/lib/abutron-quant-first/dual-broker')
DERIV = Path('/var/lib/apex/precision-history/closed-candles.sqlite3')
OUT = Path(os.environ.get('ABUTRON_FINSABER_OUTPUT', '/var/lib/abutron-quant-first/finsaber-research'))
SCHEMA = 'abutron.apex.finsaber2.native.daily_sandbox.v1'
DERIV_SYMBOLS = ('Volatility 25 Index.0','Volatility 50 Index.0','Volatility 75 Index.0')
FRAMES = ('M1','M5','M15','H1','H4','D1')

class FixedResearchEma(BaseStrategy):
    """Fixed non-optimized demonstration only: own one synthetic unit when EMA5>EMA15."""
    params = (('total_days',0),)
    def __init__(self):
        super().__init__()
        self.fast = bt.indicators.EMA(self.data.close,period=5)
        self.slow = bt.indicators.EMA(self.data.close,period=15)
    def next(self):
        if self.fast[0] > self.slow[0] and not self.position:
            self.buy(size=1)
        elif self.fast[0] < self.slow[0] and self.position:
            self.close()
        self.post_next_actions()

def ro(path):
    return sqlite3.connect('file:'+str(path)+'?mode=ro',uri=True,timeout=12)
def verified_source():
    p=DUAL/'latest.json'
    st=p.lstat()
    if (not stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode)
        or not 400<st.st_size<400000 or time.time()-st.st_mtime>360):
        raise ValueError('DUAL_BROKER_ATTESTATION_MISSING')
    data=json.loads(p.read_text())
    if (data.get('schema')!='abutron.apex.dualbroker.history_research.readonly.v1'
        or data.get('mode')!='DUAL_BROKER_SHADOW_RESEARCH_ONLY'
        or data.get('orders_enabled') is not False or data.get('execution_authorized') is not False
        or data.get('net_strategy_profitability_verified') is not False):
        raise ValueError('DUAL_BROKER_RESEARCH_NOT_SAFE')
    fps=data.get('brokers',{}).get('FP Markets',{}).get('accounts',[])
    if len(fps)!=2 or len({a.get('account_fingerprint') for a in fps})!=2:
        raise ValueError('FP_ACCOUNT_INDEPENDENCE_UNVERIFIED')
    return fps

def validate_ohlc(row,prev,broker,fp=None):
    if broker=='Deriv':
        t,o,h,l,c=row
    else:
        t,o,h,l,c,raw=row
        if not isinstance(raw,int) or not 0<=raw-t<=14*3600 or raw%86400!=0:
            raise ValueError('FP_BROKER_OFFSET_INVALID')
    if (not isinstance(t,int) or t<=prev or t>time.time()-60 or
        not all(type(x) in (int,float) and math.isfinite(x) and x>0 for x in (o,h,l,c)) or
        not l<=min(o,c)<=max(o,c)<=h):
        raise ValueError('NATIVE_DAILY_BAR_NOT_CLOSED_OR_INVALID')
    # FP D1 ticks are stamped at broker-local midnight, not UTC midnight;
    # derive session DATE from raw MT5 broker time, never fabricate timestamps.
    day=dt.datetime.fromtimestamp(raw if broker=='FP Markets' else t,dt.timezone.utc).date()
    return day, {'open':float(o),'high':float(h),'low':float(l),'close':float(c),
                 'adjusted_close':float(c),'volume':0}

def load_deriv():
    with ro(DERIV) as conn:
        conn.execute('PRAGMA query_only=ON')
        if conn.execute('PRAGMA quick_check').fetchone()[0]!='ok':
            raise ValueError('DERIV_HISTORY_DB_CORRUPT')
        records=[]
        for symbol in DERIV_SYMBOLS:
            rows=conn.execute("""SELECT start_time_utc,open,high,low,close FROM candles
                WHERE symbol=? AND timeframe='D1' ORDER BY start_time_utc""",(symbol,)).fetchall()
            if len(rows)<65:raise ValueError('DERIV_DAILY_INSUFFICIENT')
            records.append(('Deriv','',symbol,rows))
        return records

def load_fp(fps):
    db=DUAL/'fp-immutable-native-candles.sqlite3'
    with ro(db) as conn:
        conn.execute('PRAGMA query_only=ON')
        if conn.execute('PRAGMA quick_check').fetchone()[0]!='ok':
            raise ValueError('FP_HISTORY_DB_CORRUPT')
        records=[]
        for a in fps:
            f=a['account_fingerprint']
            if not isinstance(f,str) or len(f)!=24 or not all(x in '0123456789abcdef' for x in f):
                raise ValueError('FP_ACCOUNT_FINGERPRINT_INVALID')
            symbols=conn.execute("""SELECT symbol,count(*) FROM fp_candles
                WHERE account_fingerprint=? AND timeframe='D1'
                GROUP BY symbol ORDER BY symbol""",(f,)).fetchall()
            if len(symbols)!=13:raise ValueError('FP_13_DAILY_SYMBOLS_MISSING')
            for sym,count in symbols:
                rows=conn.execute("""SELECT start_time_utc,open,high,low,close,broker_time_raw
                    FROM fp_candles WHERE account_fingerprint=? AND symbol=?
                    AND timeframe='D1' ORDER BY start_time_utc""",(f,sym)).fetchall()
                if len(rows)<65:raise ValueError('FP_DAILY_UNDER_65_BARS')
                records.append(('FP Markets',f,sym,rows))
        return records

def adapter(broker,fp,symbol,rows):
    data={}
    prev=0
    for row in rows:
        day,price=validate_ohlc(row,prev,broker,fp)
        if day in data:raise ValueError('BROKER_DAILY_DUPLICATE_DATE')
        data[day]={'price':{'RESEARCH':price},'news':{'RESEARCH':[]},
                   'filing_k':{},'filing_q':{}}
        prev=row[0]
    if len(data)!=len(rows):raise ValueError('BROKER_BAR_LOSS')
    return FinsaberDataset(data=data),sorted(data)

def research_entry(broker,fp,symbol,rows):
    dataset,dates=adapter(broker,fp,symbol,rows)
    if len(dates)<65:raise ValueError('DAILY_RESEARCH_SAMPLE_TOO_SHORT')
    # A strict instrument-only smoke test of the native FINSABER-2 engine.
    # Actual broker contract value, volume, commissions and slippage are
    # unverified, so neither the hypothetical P/L nor the strategy is certified.
    cfg={'data_loader':dataset,'tickers':['RESEARCH'],
         'date_from':dates[0].isoformat(),
         'date_to':(dates[-1]+dt.timedelta(days=1)).isoformat(),
         'setup_name':'abutron_readonly_engine_integration_smoke',
         'execution_timing':'next_open','slippage_perc':0.0005,
         'liquidity_cap_pct':0.0,'cash':10000.0,
         'commission_per_share':0.0,'min_commission':0.0,
         'max_commission_rate':0.0,'save_results':False,'silence':True,
         'print_trades_table':False}
    r=FINSABERBt(cfg).run_iterative_tickers(FixedResearchEma)
    if 'RESEARCH' not in r or not isinstance(r['RESEARCH'],dict):
        raise ValueError('FINSABER_NATIVE_ENGINE_FAILED')
    metrics=r['RESEARCH']
    if not isinstance(metrics.get('total_return'),(int,float)):
        raise ValueError('FINSABER_METRICS_MISSING')
    if not math.isfinite(metrics['total_return']):
        raise ValueError('FINSABER_RESULT_INVALID')
    return {'broker':broker,'account_fingerprint':fp or None,'symbol':symbol,
      'bars':len(rows),'first_session':dates[0].isoformat(),
      'last_session':dates[-1].isoformat(),
      'framework_engine_executed':True,
      'simulation_only':True,
      'hypothetical_stock_unit_return':round(float(metrics['total_return']),6),
      'hypothetical_slippage_rate':0.0005,
      'volume_reported_by_broker':False,
      'liquidity_constraint_verified':False,'commission_verified':False,
      'contract_multiplier_verified_in_backtest':False,
      'actual_broker_net_profit_verified':False,
      'strategy_validation_status':'SMOKE_TEST_ONLY_NOT_TRADE_ELIGIBLE'}

def evaluate():
    fps=verified_source()
    records=load_deriv()+load_fp(fps)
    if len(records)!=29:raise ValueError('BROKER_UNIVERSE_MISMATCH')
    results=[]
    for broker,fp,sym,bars in records:
        results.append(research_entry(broker,fp,sym,bars))
    if sum(x['broker']=='Deriv' for x in results)!=3 or sum(x['broker']=='FP Markets' for x in results)!=26:
        raise ValueError('BROKER_RESULT_COUNT_MISMATCH')
    return {'schema':SCHEMA,'checked_at_utc':dt.datetime.now(dt.timezone.utc).isoformat(),
      'status':'NATIVE_FINSABER_2_ENGINE_ACTIVE_RESEARCH_ONLY',
      'finsaber_version':'2.0.1','strategy':'fixed EMA 5/15 next-open test (not optimized)',
      'native_brokers':['Deriv','FP Markets'],'instruments_tested':len(results),
      'results':results,'real_trade_authority':False,'orders_enabled':False,
      'risk_settings_modified':False,'account_switches_modified':False,
      'broker_operations_performed':0,'net_profitable_edge_verified':False,
      'live_or_demo_order_promotion_allowed':False,
      'warning':'Backtrader stock-unit hypothetical P/L is NOT broker contract P/L. Broker volumes, slippage and commissions are NOT independently attested. No model promoted.'}

def main():
    data=evaluate()
    OUT.mkdir(mode=0o750,parents=True,exist_ok=True)
    path=OUT/'latest.json'
    if path.is_symlink():raise ValueError('UNSAFE_OUTPUT_REDIRECT')
    tmp=OUT/('.finsaber-out-'+str(os.getpid()))
    with tmp.open('x') as f:
        json.dump(data,f,indent=2,sort_keys=True,allow_nan=False);f.flush();os.fsync(f.fileno())
    os.chmod(tmp,0o640);os.replace(tmp,path)
    print(json.dumps({'status':data['status'],
        'deriv_instruments':3,'fp_instruments':26,'results':len(data['results']),
        'orders_enabled':False,'net_profitable_edge_verified':False}))
if __name__=='__main__':main()
