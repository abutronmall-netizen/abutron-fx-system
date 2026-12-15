#!/usr/bin/env python3
"""Causal, prospective, broker-price-only forward observation for frozen Qwen factor cohort.
Pure research: no trade/MT5/native-order permission or broker-side effects.
"""
from __future__ import annotations
import datetime as dt, hashlib, importlib.util, json, math, os, sqlite3, tempfile
from pathlib import Path

ROOT=Path('/var/lib/abutron-quant-first/rdagent-qwen-discovery')
RESEARCH=ROOT/'latest.json'
COHORT=ROOT/'frozen-cohort-v1.json'
DB=ROOT/'prospective.sqlite3'
RESULT=ROOT/'forward-latest.json'
MARKET=Path('/var/lib/apex/operator-live/native-market.json')
MODULE=Path('/opt/abutron-research/quant-entry/bounded_qwen_factor_discovery_v1.py')
SYMBOLS=['Volatility '+s+' Index.0' for s in ('10','25','50','75','100')]
HOLD=6
BAR=300
STRESS=(5.,10.)
def now():
    return dt.datetime.now(dt.timezone.utc)
def read(p,limit):
    if p.is_symlink() or not p.is_file() or not 0<p.stat().st_size<limit:raise ValueError('UNTRUSTED_SOURCE '+str(p))
    return json.loads(p.read_text())
def atomic(p,data):
    if p.is_symlink():raise ValueError('OUTPUT_SYMLINK')
    fd,tmp=tempfile.mkstemp(prefix='.causal-factor-',dir=str(p.parent))
    try:
        with os.fdopen(fd,'w') as f:
            json.dump(data,f,indent=2,allow_nan=False);f.write('\n');f.flush();os.fsync(f.fileno())
        os.chmod(tmp,0o640);os.replace(tmp,p)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
def frozen():
    if COHORT.is_file():return read(COHORT,250000)
    x=read(RESEARCH,<num>)
    if x.get('schema')!='abutron.factor_discovery.qwen_bounded.v1' or x.get('qwen',{}).get('status')!='VERIFIED_JSON_SELECTION':
        raise ValueError('NO_VERIFIED_QWEN_FACTOR_COHORT')
    selected=x['selected_factor_ids'];models={}
    for sym in SYMBOLS:
        m={}
        for factor in selected:
            z=x['models'][sym][factor]
            if not all(k in z for k in ('trained_factor_mean','trained_factor_std','factor_direction_from_train','training_reference_last_bar_utc')):
                continue
            params={'factor_id':factor,'direction':int(z['factor_direction_from_train']),
              'mean':float(z['trained_factor_mean']),'std':float(z['trained_factor_std']),
              'threshold_std':float(z['threshold_std']),'trained_at_reference':z['training_reference_last_bar_utc']}
            version=hashlib.sha256(json.dumps([sym,params,x['broker_history_sha256']],sort_keys=True).encode()).hexdigest()
            params['model_version']=version;m[factor]=params
        models[sym]=m
    if not all(len(m)>=1 for m in models.values()):raise ValueError('FACTOR_FIT_PARAMETERS_MISSING')
    cohort={'schema':'abutron.quant.immutable_bounded_factor_cohort.v1',
      'frozen_at_utc':now().isoformat(),'research_report_sha256':hashlib.sha256(RESEARCH.read_bytes()).hexdigest(),
      'native_broker_history_sha256':x['broker_history_sha256'],'qwen_selection_verified':True,
      'lookahead_prevention':'FIRST_FUTURE_M5_OPEN_AFTER_TIMESTAMPED_SIGNAL',
      'outcome_horizon_bars':HOLD,'stress_bps':list(STRESS),'models':models,
      'new_order_authority':False,'promoted_models':0}
    atomic(COHORT,cohort)
    return cohort
def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS signals(
       symbol TEXT NOT NULL, factor TEXT NOT NULL, model_version TEXT NOT NULL,
       signal_m5 INTEGER NOT NULL, first_observed_utc TEXT NOT NULL,
       future_entry_m5 INTEGER NOT NULL, future_exit_m5 INTEGER NOT NULL,
       side TEXT NOT NULL, signal_bar_sha TEXT NOT NULL,
       status TEXT NOT NULL, entry_price REAL, exit_price REAL,
       net5_bps REAL, net10_bps REAL, resolved_utc TEXT,
       PRIMARY KEY(symbol,factor,model_version,signal_m5))""")
    db.execute("CREATE INDEX IF NOT EXISTS signals_maturity ON signals(status,future_exit_m5)")
def closed_index(m5,ts):
    return next((j for j in range(len(m5)-1,-1,-1)
                 if int(m5[j]['time'])+300<=ts),None)
def normalize(m5):
    rows=[]
    last=0
    for m in m5:
        t=int(m['time']);v=[float(m[k]) for k in ('open','high','low','close')]
        if t<=last or t%300 or not all(math.isfinite(z) and z>0 for z in v) or v[2]>min(v[0],v[3]) or v[1]<max(v[0],v[3]):
            raise ValueError('BROKER_M5_INVALID')
        rows.append((t,*v));last=t
    return rows
def complete(db,nowts,market):
    pending=db.execute("select symbol,factor,model_version,signal_m5,future_entry_m5,future_exit_m5,side from signals where status='WAITING'").fetchall()
    resolved=0;rejected=0
    for sym,factor,version,signal,entry,exit,side in pending:
        marketrows=market['data'].get(sym,{}).get('M5',[])
        bars={int(z['time']):z for z in marketrows}
        if nowts<exit+300:continue
        if not (entry in bars and exit in bars):
            # Old candle may have rolled off the 100-bar broker feed: do not invent a fill.
            if nowts>exit+100*300:
                db.execute("update signals set status='INVALID_MISSING_FUTURE_BARS' where symbol=? and factor=? and model_version=? and signal_m5=?",(sym,factor,version,signal));rejected+=1
            continue
        times=list(range(entry,exit+300,300))
        if not all(t in bars for t in times):
            db.execute("update signals set status='INVALID_BROKER_M5_GAP' where symbol=? and factor=? and model_version=? and signal_m5=?",(sym,factor,version,signal));rejected+=1;continue
        en=float(bars[entry]['open']);ex=float(bars[exit]['open'])
        if not math.isfinite(en) or not math.isfinite(ex) or en<=0 or ex<=0:raise ValueError('BROKER_OPEN_PRICE_INVALID')
        gross=(1 if side=='BUY' else -1)*10000*(ex/en-1)
        db.execute("""update signals set status='MATURED_MARKET_SHADOW',entry_price=?,exit_price=?,net5_bps=?,net10_bps=?,resolved_utc=? where symbol=? and factor=? and model_version=? and signal_m5=?""",
            (en,ex,gross-5,gross-10,now().isoformat(),sym,factor,version,signal));resolved+=1
    return resolved,rejected

def main():
    ROOT.mkdir(parents=True,exist_ok=True,mode=0o750)
    import fcntl
    with (ROOT/'forward.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        c=frozen()
        if c['schema']!='abutron.quant.immutable_bounded_factor_cohort.v1' or not c['qwen_selection_verified']:
            raise ValueError('COHORT_INTEGRITY_INVALID')
        market=read(MARKET,<num>);ts=now().timestamp()
        source_time=dt.datetime.fromisoformat(market['generated_at_utc'].replace('Z','+00:00')).timestamp()
        if market.get('source')!='Deriv DEMO MT5' or market.get('execution_enabled') is not False or not 0<=ts-source_time<=180:
            raise ValueError('BROKER_LIVE_READONLY_SOURCE_STALE_OR_WRONG')
        s=importlib.util.spec_from_file_location('bounded_verified_factor',str(MODULE))
        mod=importlib.util.module_from_spec(s);s.loader.exec_module(mod)
        db=sqlite3.connect(DB,timeout=5)
        try:
            db.execute('PRAGMA busy_timeout=4000');schema(db)
            matured,invalid=complete(db,ts,market)
            captured=0
            entry=(int(ts)//300+1)*300
            for sym in SYMBOLS:
                bars=market['data'][sym]['M5']
                rows=normalize(bars)
                idx=closed_index(bars,ts)
                if idx is None or idx<80:continue
                signal=rows[idx][0]
                if not 0<=ts-(signal+300)<=180:continue
                barsha=hashlib.sha256(json.dumps(bars[idx],sort_keys=True).encode()).hexdigest()
                for factor,p in c['models'][sym].items():
                    if p['model_version']=='' or p['std']<=0:raise ValueError('BAD_FROZEN_FACTOR_FIT')
                    last=db.execute("SELECT max(signal_m5) FROM signals WHERE symbol=? AND factor=? AND model_version=?",
                          (sym,factor,p['model_version'])).fetchone()[0]
                    if last is not None and signal-last<7*300:continue
                    value=mod.calc(factor,rows,idx)
                    if not math.isfinite(value) or abs(value-p['mean'])<p['threshold_std']*p['std']:continue
                    side='BUY' if p['direction']*(value-p['mean'])>0 else 'SELL'
                    # Future entry must be strictly after observation, never the current candle.
                    assert entry>ts and entry>=signal+300
                    db.execute("""INSERT OR IGNORE INTO signals(symbol,factor,model_version,signal_m5,first_observed_utc,
                     future_entry_m5,future_exit_m5,side,signal_bar_sha,status)
                     VALUES(?,?,?,?,?,?,?,?,?,'WAITING')""",
                     (sym,factor,p['model_version'],signal,now().isoformat(),entry,entry+HOLD*300,side,barsha))
                    captured+=db.execute('SELECT changes()').fetchone()[0]
            db.commit()
            total=db.execute("select count(*) from signals").fetchone()[0]
            mature=db.execute("select count(*) from signals where status='MATURED_MARKET_SHADOW'").fetchone()[0]
            pending=db.execute("select count(*) from signals where status='WAITING'").fetchone()[0]
        finally:db.close()
        report={'schema':'abutron.factor_discovery.causal_forward.v1','checked_at_utc':now().isoformat(),
          'status':'CAUSAL_FUTURE_M5_MARKET_SHADOW_ACTIVE','cohort_frozen_utc':c['frozen_at_utc'],
          'qwen_selection_verified':True,'model_count':sum(len(v) for v in c['models'].values()),
          'signals_captured_this_run':captured,'outcomes_matured_this_run':matured,
          'invalidated_this_run':invalid,'journal_total':total,'matured_total':mature,'pending_total':pending,
          'fresh_model_positive_net_edge_proven':False,'actual_broker_order_slippage_verified':False,
          'orders_sent':0,'no_automatic_order_authority':True}
        atomic(RESULT,report)
        print('CAUSAL_FACTOR_FORWARD','new',captured,'matured',mature,'pending',pending,'orders',0)

if __name__=='__main__':main()
