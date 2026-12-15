#!/usr/bin/env python3
"""ABUTRON live 5-symbol quantitative entry SHADOW scorer.
Reads authenticated broker M5/H1, pinned Qlib-trained coefficients and Qwen status.
Produces BUY/SELL/HOLD research snapshots ONLY. Absolutely no order/MT5/control writes.
"""
from __future__ import annotations
import datetime as dt,hashlib,json,math,os,statistics,sys,tempfile
from pathlib import Path
ROOT=Path('/var/lib/abutron-quant-first/quant-entry-qlib')
MODEL=ROOT/'historical-quant-model-v1.json'
MARKET=Path('/var/lib/apex/operator-live/native-market.json')
QWEN=Path('/var/lib/abutron-scanner-llm/latest.json')
RESULT=ROOT/'latest.json'
FEATURES=['ret1','ret3','ret12','ret36','ma_gap20','ma_gap50','vol20','range20','wick','body']
SYMBOLS=tuple('Volatility '+x+' Index.0' for x in ('10','25','50','75','100'))

def nowutc():return dt.datetime.now(dt.timezone.utc)

def read(path,maximum):
    if path.is_symlink() or not path.is_file() or path.stat().st_size>=maximum:
        raise ValueError('UNTRUSTED_RESEARCH_SOURCE '+str(path))
    return json.loads(path.read_text())

def numbers(rows):
    if not isinstance(rows,list) or len(rows)<70:raise ValueError('BROKER_BARS_INSUFFICIENT')
    for a,b in zip(rows,rows[1:]):
        if not isinstance(a,dict) or not isinstance(b,dict):raise ValueError('BAD_BROKER_FRAME')
        if int(b['time'])-int(a['time'])!=300:raise ValueError('BROKER_M5_GAP')
    for r in rows:
        o,h,l,c=tuple(float(r[x]) for x in ('open','high','low','close'))
        if not all(math.isfinite(t) and t>0 for t in (o,h,l,c)) or l>min(o,c) or h<max(o,c):
            raise ValueError('BROKER_OHLC_INVALID')
    return [float(r['close']) for r in rows]

def features(m5):
    cs=numbers(m5)
    last=m5[-1]
    c=cs[-1]
    o,h,l=[float(last[x]) for x in ('open','high','low')]
    def ret(n):return 10000*(c/cs[-n-1]-1)
    lr=[math.log(cs[j]/cs[j-1]) for j in range(len(cs)-20,len(cs))]
    return [ret(1),ret(3),ret(12),ret(36),
      10000*(c/(sum(cs[-20:])/20)-1),
      10000*(c/(sum(cs[-50:])/50)-1),
      10000*statistics.stdev(lr),
      10000*(max(float(x['high']) for x in m5[-20:])-min(float(x['low']) for x in m5[-20:]))/c,
      10000*((c-l)-(h-c))/c,10000*(c-o)/c]

def score(vec,model):
    if len(vec)!=len(FEATURES) or len(model['coefficients'])!=len(FEATURES):
        raise ValueError('MODEL_DIMENSION_MISMATCH')
    if len(model['standard_scaler_mean'])!=len(FEATURES):raise ValueError('MODEL_SCALER_INVALID')
    result=float(model['intercept'])
    for x,mean,scale,coef in zip(vec,model['standard_scaler_mean'],model['standard_scaler_scale'],model['coefficients']):
        if not all(math.isfinite(float(z)) for z in (x,mean,scale,coef)) or scale<=0:
            raise ValueError('BAD_FEATURE_OR_COEFFICIENT')
        result+=(x-mean)/scale*coef
    if not math.isfinite(result):raise ValueError('NONFINITE_MODEL_PREDICTION')
    return result

def report(now=None):
    now=now or nowutc()
    models=read(MODEL,300000)
    market=read(MARKET,<num>)
    assert models['schema']=='abutron.quant.rdagent_qlib.five_symbol_entry_model.v1'
    if models['automated_execution_authorized'] is not False or models['promotion_passed']!=0:
        raise ValueError('QUANT_MODEL_HAS_UNAUTHORIZED_EXECUTION')
    if set(models['models'])!=set(SYMBOLS) or models['features']!=FEATURES:
        raise ValueError('QUANT_MODEL_IDENTITY_MISMATCH')
    if market.get('source')!='Deriv DEMO MT5' or market.get('execution_enabled') is not False:
        raise ValueError('BROKER_FEED_IDENTITY_UNTRUSTED')
    if set(SYMBOLS)-set(market['data']):raise ValueError('BROKER_SYMBOL_MISSING')
    source_ts=dt.datetime.fromisoformat(market['generated_at_utc'].replace('Z','+00:00'))
    age=(now-source_ts).total_seconds()
    if age<0 or age>150:raise ValueError('BROKER_FEED_STALE')
    qwen={}
    try:
        q=read(QWEN,200000)
        qwen={'status':q.get('status'),'model':q.get('model'),
              'checked_at_utc':q.get('checked_at_utc'),
              'order_execution_modified':q.get('order_execution_modified')}
    except (OSError,ValueError,TypeError,KeyError):
        qwen={'status':'UNVERIFIED','model':None}
    decisions={}
    for sym in SYMBOLS:
        frames=market['data'][sym]
        m5=frames['M5']
        h1=frames['H1']
        if not m5 or not h1:raise ValueError('M5_H1_MISSING')
        bar=int(m5[-1]['time'])
        agebar=now.timestamp()-(bar+300)
        if agebar<0 or agebar>400:
            decisions[sym]={'proposal':'HOLD','reason':'M5_STALE_OR_NOT_COMPLETED',
                'last_closed_m5':bar,'broker_data_age_sec':round(agebar,2)}
            continue
        vec=features(m5)
        m=models['models'][sym]
        pred=score(vec,m)
        limit=float(m['signal_min_abs_pred_bps'])
        # A historical model's predicted movement is NOT an approved profit expectation.
        side='BUY' if pred>=limit else 'SELL' if pred<=-limit else 'HOLD'
        h1closes=[float(x['close']) for x in h1[-6:]]
        if not all(math.isfinite(z) and z>0 for z in h1closes):raise ValueError('H1_BAD')
        # Completed H1 trend veto. Never reverses a model sign.
        slope=10000*(h1closes[-1]/h1closes[-5]-1)
        if side=='BUY' and slope<=0:side='HOLD'
        elif side=='SELL' and slope>=0:side='HOLD'
        decisions[sym]={
            'proposal':side,'reason':'RESEARCH_THRESHOLD_MET_NOT_ORDER_APPROVED' if side!='HOLD' else 'MODEL_EDGE_BELOW_THRESHOLD_OR_H1_VETO',
            'last_closed_m5':bar,'forecast_30min_gross_bps':round(pred,5),
            'threshold_bps':limit,'completed_h1_trend_bps':round(slope,5),
            'broker_data_age_sec':round(agebar,2),'feature_hash':hashlib.sha256(json.dumps(vec,separators=(',',':')).encode()).hexdigest(),
            'strategy_id':m['strategy_id'],'model_training_latest_bar':m['last_history_m5'],
            'trade_promotion_approved':False,
        }
    return {'schema':'abutron.quant.rdagent_qlib.live_entry_shadow.v1',
      'checked_at_utc':now.isoformat(),'status':'ACTIVE_RESEARCH_ONLY_NO_ORDER_AUTHORITY',
      'model_sha256':hashlib.sha256(MODEL.read_bytes()).hexdigest(),
      'qlib_daily_factor_provenance_verified':models['qlib']['provider_verified'],
      'five_symbol_coverage':5,'engine':'Qlib+scikit-learn Ridge trained M5 + completed-H1 veto',
      'research_proposals':decisions,'qwen_existing_scanner_reviewer':qwen,
      'execution_enabled':False,'orders_sent':0,'broker_positions_modified':False,
      'model_promotions_approved':0,'qwen_review_connected_to_new_quant_signals':False,
      'new_trade_authorization_from_this_report':False}

def main():
    data=report()
    ROOT.mkdir(parents=True,exist_ok=True)
    if RESULT.is_symlink():raise ValueError('UNTRUSTED_OUTPUT')
    fd,temp=tempfile.mkstemp(prefix='.quant-entry-shadow-',dir=ROOT)
    try:
        with os.fdopen(fd,'w') as f:
            json.dump(data,f,indent=2,allow_nan=False);f.write('\n')
            f.flush();os.fsync(f.fileno())
        os.chmod(temp,0o640)
        os.replace(temp,RESULT)
    finally:
        if os.path.exists(temp):os.unlink(temp)
    print('QUANT_ENTRY_SHADOW',data['checked_at_utc'],'PROPOSALS',
          {s:x['proposal'] for s,x in data['research_proposals'].items()},
          'QWEN',data['qwen_existing_scanner_reviewer'].get('status'),'BROKER_ORDERS',0)

if __name__=='__main__':main()

