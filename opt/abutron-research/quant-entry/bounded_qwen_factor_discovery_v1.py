#!/usr/bin/env python3
"""Bounded Qwen-assisted broker-native quantitative factor research.
Source-verified RD-Agent(Q) and Qlib are inputs; upstream autonomous agent is NOT running.
No trading, MT5, native order, broker credential or permission capabilities.
"""
from __future__ import annotations
import datetime as dt, fcntl, hashlib, json, math, os, sqlite3, statistics, tempfile, urllib.request
from pathlib import Path

ROOT=Path('/var/lib/abutron-quant-first/rdagent-qwen-discovery')
DB=Path('/var/backups/abutron-signal-repair-20261106T2155Z/broker_long_candles.sqlite3')
QLIB=Path('/var/lib/abutron-quant-first/rdagent-qlib/latest.json')
UPSTREAM=Path('/opt/abutron-research/upstream/RD-Agent-484776c/rdagent')
MODEL='apex-qwen25-fast:latest'
SYMBOLS=['Volatility '+s+' Index.0' for s in ('10','25','50','75','100')]
FACTORS=(
 'momentum_3','momentum_12','momentum_36','reversion_3','reversion_12',
 'trend_gap_9_21','trend_gap_21_55','wick_imbalance','close_location_20',
 'range_break_20','bar_pressure','mean_gap_20','return_acceleration',
 'volatility_regime','range_compression','body_to_range'
)
MAX_SELECTED=4
MAX_CANDLES=60000
HOLD=6
STRIDE=7
COST_STRESS_BPS=10.0

def read_json(p,limit=200000):
    if p.is_symlink() or not p.is_file() or p.stat().st_size>limit:
        raise ValueError('UNTRUSTED_SOURCE')
    return json.loads(p.read_text())

def qwen_candidates():
    prompt=('You are a conservative quantitative research hypothesis generator. '
     'Choose exactly four different factor IDs from this exact list: '+', '.join(FACTORS)+'. '
     'Favor low redundancy and multiple time scales. No code, no order instructions. '
     'Return JSON only, with key factor_ids containing a list of IDs.')
    data=json.dumps({'model':MODEL,'prompt':prompt,'format':'json','stream':False,
      'options':{'temperature':0.1,'num_predict':115,'num_ctx':1024},'keep_alive':'3m'}).encode()
    try:
        req=urllib.request.Request('http://127.0.0.1:11434/api/generate',data=data,
                 headers={'Content-Type':'application/json'},method='POST')
        with urllib.request.urlopen(req,timeout=100) as r:
            msg=json.loads(r.read(50000))
        parsed=json.loads(msg['response'])
        ids=parsed.get('factor_ids',[])
        if not isinstance(ids,list):raise ValueError('QWEN_WRONG_SCHEMA')
        if len(ids)==1 and isinstance(ids[0],list):ids=ids[0]  # Qwen may nest one JSON array
        unique=[]
        for x in ids:
            if isinstance(x,str) and x in FACTORS and x not in unique:unique.append(x)
        if not unique:raise ValueError('QWEN_NO_VALID_FACTOR_IDS')
        return unique[:MAX_SELECTED],{'status':'VERIFIED_JSON_SELECTION','model':MODEL}
    except Exception as e:
        # Never invent a new LLM selection by silently substituting four
        # arbitrary, historically loss-making whitelist factors.
        # Reuse ONLY the previously frozen, Qwen-verified cohort with explicit
        # degraded attribution. No new model version or order authority.
        frozen=ROOT/'frozen-cohort-v1.json'
        if frozen.is_file() and not frozen.is_symlink():
            prior=read_json(frozen,250000)
            if (prior.get('schema')=='abutron.quant.immutable_bounded_factor_cohort.v1'
                and prior.get('qwen_selection_verified') is True
                and prior.get('new_order_authority') is False
                and set(prior.get('models',{}))==set(SYMBOLS)):
                selected=list(prior['models'][SYMBOLS[0]])
                if (len(selected)==MAX_SELECTED and
                    len(set(selected))==MAX_SELECTED and
                    all(x in FACTORS for x in selected) and
                    all(list(prior['models'][sym])==selected for sym in SYMBOLS)):
                    return selected,{'status':'REUSED_PRIOR_QWEN_VERIFIED_FROZEN_HYPOTHESES',
                        'model':MODEL,'error_type':type(e).__name__,
                        'new_ai_selection_succeeded':False,
                        'fallback_whitelist_disabled':True,
                        'not_new_entry_model_evidence':True}
        return [],{'status':'QWEN_UNAVAILABLE_NO_NEW_HYPOTHESES',
                   'model':MODEL,'error_type':type(e).__name__,
                   'new_ai_selection_succeeded':False,
                   'fallback_whitelist_disabled':True,
                   'not_new_entry_model_evidence':True}

def source_candles(symbol):
    db=sqlite3.connect('file:'+str(DB)+'?mode=ro',uri=True,timeout=5)
    try:
        db.execute('PRAGMA query_only=ON')
        rows=db.execute('select start_time_utc,open,high,low,close from candles '
                        'where symbol=? AND timeframe=\'M5\' '
                        'order by start_time_utc DESC limit ?', (symbol,MAX_CANDLES)).fetchall()
    finally:db.close()
    rows.reverse()
    if len(rows)<10000:raise ValueError('INSUFFICIENT_BROKER_M5_HISTORY')
    prev=0
    for t,o,h,l,c in rows:
        vals=(o,h,l,c)
        if t<=prev or t%300 or not all(math.isfinite(v) and v>0 for v in vals) or l>min(o,c) or h<max(o,c):
            raise ValueError('BROKER_DATA_INTEGRITY')
        prev=t
    return rows

def calc(name,rows,i):
    _,o,h,l,c=rows[i]
    cl=lambda j:rows[j][4]
    avg=lambda n:sum(cl(j) for j in range(i-n+1,i+1))/n
    ret=lambda n:10000*(c/cl(i-n)-1)
    if name=='momentum_3':return ret(3)
    if name=='momentum_12':return ret(12)
    if name=='momentum_36':return ret(36)
    if name=='reversion_3':return -ret(3)
    if name=='reversion_12':return -ret(12)
    if name=='trend_gap_9_21':return 10000*(avg(9)/avg(21)-1)
    if name=='trend_gap_21_55':return 10000*(avg(21)/avg(55)-1)
    if name=='wick_imbalance':return 10000*((min(o,c)-l)-(h-max(o,c)))/c
    if name=='close_location_20':
        hh=max(rows[j][2] for j in range(i-19,i+1))
        ll=min(rows[j][3] for j in range(i-19,i+1))
        return (c-ll)/(hh-ll+1e-12)-0.5
    if name=='range_break_20':
        hh=max(rows[j][2] for j in range(i-20,i))
        ll=min(rows[j][3] for j in range(i-20,i))
        return 10000*(c-(hh+ll)*0.5)/c
    if name=='bar_pressure':return 10000*(c-o)/c
    if name=='mean_gap_20':return 10000*(c/avg(20)-1)
    if name=='return_acceleration':return ret(3)-ret(12)/4
    if name=='volatility_regime':
        r=[math.log(cl(j)/cl(j-1)) for j in range(i-59,i+1)]
        return statistics.pstdev(r[-20:])/(statistics.pstdev(r)+1e-12)
    if name=='range_compression':
        small=max(rows[j][2] for j in range(i-5,i+1))-min(rows[j][3] for j in range(i-5,i+1))
        wide=max(rows[j][2] for j in range(i-19,i+1))-min(rows[j][3] for j in range(i-19,i+1))
        return small/(wide+1e-12)
    if name=='body_to_range':return (c-o)/(h-l+1e-12)
    raise ValueError('UNKNOWN_FACTOR')

def segment(values):
    n=len(values)
    a=int(n*.60); b=int(n*.80)
    return values[:a],values[a:b],values[b:]

def evidence(rows,name):
    sample=[]
    for i in range(80,len(rows)-HOLD-1,STRIDE):
        # Signalled after M5 close, filled only at NEXT M5 open. Future never leaks into features.
        if any(rows[j+1][0]-rows[j][0]!=300 for j in range(i,i+HOLD+1)):
            continue
        x=calc(name,rows,i)
        entry=rows[i+1][1]; exit_price=rows[i+HOLD+1][1]
        y=10000*(exit_price/entry-1)
        if math.isfinite(x) and math.isfinite(y): sample.append((x,y,rows[i][0]))
    train,val,inspected=segment(sample)
    if min(map(len,(train,val,inspected)))<100:raise ValueError('INSUFFICIENT_SAMPLES')
    xm=statistics.mean(v[0] for v in train)
    xs=statistics.pstdev(v[0] for v in train)
    if xs<=1e-9:raise ValueError('CONSTANT_FACTOR')
    ym=statistics.mean(v[1] for v in train)
    covariance=sum((x-xm)*(y-ym) for x,y,_ in train)/len(train)
    direction=1 if covariance>0 else -1
    threshold=.55*xs
    def assess(pts):
        profits=[]
        for x,y,_ in pts:
            if abs(x-xm)<threshold:continue
            side=direction*(1 if x>xm else -1)
            profits.append(side*y-COST_STRESS_BPS)
        if not profits:return {'trades':0,'mean_net_stress_bps':None,'lower95_bps':None}
        mean=statistics.mean(profits)
        lower=mean-1.96*statistics.stdev(profits)/math.sqrt(len(profits)) if len(profits)>1 else None
        return {'trades':len(profits),'mean_net_stress_bps':round(mean,4),
                'lower95_bps':round(lower,4) if lower is not None else None}
    return {'trained_factor_mean':round(xm,12),'trained_factor_std':round(xs,12),'threshold_std':0.55,
            'training_reference_last_bar_utc':dt.datetime.fromtimestamp(train[-1][2],dt.timezone.utc).isoformat(),
            'symbol_bars':len(rows),'train_count':len(train),'validation_count':len(val),
            'historical_inspected_count':len(inspected),
            'factor_direction_from_train':direction,'train':assess(train),
            'validation':assess(val),'inspected_historical':assess(inspected),
            'holdout_independent_for_promotion':False,
            'prospective_forward_samples':0,
            'eligible_for_order_promotion':False}

def publish(data):
    ROOT.mkdir(parents=True,exist_ok=True,mode=0o750)
    dst=ROOT/'latest.json'
    if dst.is_symlink():raise ValueError('RESEARCH_REPORT_SYMLINK')
    fd,tmp=tempfile.mkstemp(dir=ROOT,prefix='.bounded-factor-')
    try:
        with os.fdopen(fd,'w') as o:
            json.dump(data,o,indent=2,allow_nan=False)
            o.write('\n');o.flush();os.fsync(o.fileno())
        os.chmod(tmp,0o640);os.replace(tmp,dst)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)

def main():
    ROOT.mkdir(parents=True,exist_ok=True,mode=0o750)
    with (ROOT/'run.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        q=read_json(QLIB)
        if q['status']!='ISOLATED_QLIB_NATIVE_BROKER_DATA_READY' or q['dataset_series']!=29 or not UPSTREAM.is_dir():
            raise ValueError('RDAGENT_QLIB_SOURCE_NOT_VERIFIED')
        selected,llm=qwen_candidates()
        out={}
        for sym in SYMBOLS:
            rows=source_candles(sym)
            out[sym]={}
            for factor in selected:
                try:out[sym][factor]=evidence(rows,factor)
                except (ValueError,ArithmeticError) as e:
                    out[sym][factor]={'status':'REJECTED','reason':str(e)[:90],
                                      'eligible_for_order_promotion':False}
        report={'schema':'abutron.factor_discovery.qwen_bounded.v1',
         'checked_at_utc':dt.datetime.now(dt.timezone.utc).isoformat(),
         'status':'BOUNDED_FACTOR_RESEARCH_ACTIVE_NOT_TRADE_APPROVED',
         'upstream_rdagent_q_source_present':True,
         'official_rdagent_q_autonomous_loop_active':False,
         'qlib_broker_data_provenance_verified':True,
         'qwen':llm,'factor_catalog_count':len(FACTORS),'selected_factor_ids':selected,
         'actual_qwen_selection_fresh':llm['status']=='VERIFIED_JSON_SELECTION',
         'fallback_whitelist_disabled':True,
         'cost_adjusted_validation_positive_models':sum(
            v.get('validation',{}).get('mean_net_stress_bps',float('-inf'))>0
            for factors in out.values() for v in factors.values()
            if v.get('validation',{}).get('mean_net_stress_bps') is not None),
         'historical_validation_is_not_prospective_edge_proof':True,
         'symbols':SYMBOLS,'source':'AUTHENTICATED_DERIV_DEMO_HISTORICAL_M5',
         'broker_history_sha256':hashlib.file_digest(DB.open('rb'),'sha256').hexdigest(),
         'sample_stride_bars':STRIDE,'outcome_horizon_m5_bars':HOLD,
         'hypothetical_roundtrip_cost_stress_bps':COST_STRESS_BPS,
         'legacy_six_strategy_families_used':False,
         'models':out,'validated_promotions':0,
         'minimum_fresh_prospective_samples_per_model':200,
         'minimum_distinct_utc_days':None,
         'fixed_14_day_wait_removed':True,
         'order_execution_enabled':False,'new_orders_sent':0,
         'no_automatic_trading_authority':True}
        publish(report)
        print('BOUNDED_RESEARCH_ACTIVE','QWEN',llm['status'],
              'FACTORS',len(selected),'SYMBOLS',len(out),'ORDERS',0)
if __name__=='__main__':main()
