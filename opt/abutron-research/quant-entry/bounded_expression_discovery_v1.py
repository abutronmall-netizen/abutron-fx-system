#!/usr/bin/env python3
"""ABUTRON constrained RD-Agent(Q)-style Qwen factor expression discovery.
Qwen proposes typed 2-input expressions from authenticated broker-native price factors.
No LLM-generated Python, arbitrary execution, network except loopback Ollama, or trading orders.
This is a bounded ABUTRON adaptation, not the unmodified Microsoft RD-Agent loop.
"""
from __future__ import annotations
import datetime as dt,hashlib,importlib.util,json,math,os,statistics,tempfile,urllib.request
from pathlib import Path

BASE=Path('/var/lib/abutron-quant-first/rdagent-qwen-discovery')
OUTPUT=BASE/'expression-discovery-latest.json'
EXPR_COHORT=BASE/'expression-frozen-cohort-v1.json'
QLIB=Path('/var/lib/abutron-quant-first/rdagent-qlib/latest.json')
ROOT=Path('/opt/abutron-research/quant-entry')
SOURCE=ROOT/'bounded_qwen_factor_discovery_v1.py'
MODEL='apex-qwen25-fast:latest'
PRIMITIVES=('momentum_3','momentum_12','momentum_36','trend_gap_9_21',
            'trend_gap_21_55','wick_imbalance','range_break_20',
            'volatility_regime','mean_gap_20','body_to_range')
OPERATORS=('add','subtract','multiply')
MAX_CANDIDATES=3
MAX_HISTORY=60000
HORIZON=6
SAMPLE_STRIDE=7
STRESS_BPS=10.0

def read(p,max_bytes):
    if p.is_symlink() or not p.is_file() or p.stat().st_size>max_bytes or p.stat().st_size<10:
        raise ValueError('UNTRUSTED_RESEARCH_SOURCE')
    return json.loads(p.read_text())
def atomic(p,value):
    if p.is_symlink():raise ValueError('UNTRUSTED_OUTPUT')
    fd,temp=tempfile.mkstemp(dir=str(p.parent),prefix='.abutron-expr-')
    try:
        with os.fdopen(fd,'w') as f:
            json.dump(value,f,sort_keys=True,indent=2,allow_nan=False);f.write('\n')
            f.flush();os.fsync(f.fileno())
        os.chmod(temp,0o640);os.replace(temp,p)
    finally:
        if os.path.exists(temp):os.unlink(temp)
def qwen_expressions():
    prompt=('Quant researcher: propose exactly 3 distinct two-input, causal, price-only factors. '
     'Allowed feature IDs: '+', '.join(PRIMITIVES)+'. '
     'Allowed operations: add, subtract, multiply. Use only these IDs and operations, no executable code. '
     'Return JSON with key candidates whose value is an array of objects, each exactly containing keys left, op, right. '
     'Example: {"candidates":[{"left":"momentum_12","op":"subtract","right":"momentum_3"}]}')
    payload=json.dumps({'model':MODEL,'prompt':prompt,'format':'json','stream':False,
     'options':{'temperature':0.2,'num_predict':210,'num_ctx':1024},'keep_alive':'5m'}).encode()
    req=urllib.request.Request('http://127.0.0.1:11434/api/generate',
     data=payload,headers={'Content-Type':'application/json'},method='POST')
    with urllib.request.urlopen(req,timeout=45) as r:
        obj=json.loads(r.read(40000))
    raw=json.loads(obj['response'])
    cand=raw.get('candidates')
    if isinstance(cand,list) and len(cand)==1 and isinstance(cand[0],list):
        cand=cand[0]
    if not isinstance(cand,list):raise ValueError('QWEN_CANDIDATE_LIST_INVALID')
    valid=[];seen=set()
    for p in cand:
        if not isinstance(p,dict) or set(p)!={'left','op','right'}:continue
        left,op,right=p['left'],p['op'],p['right']
        if left not in PRIMITIVES or right not in PRIMITIVES or op not in OPERATORS or left==right:
            continue
        # Canonicalize commutative expressions to reject duplicates.
        if op in ('add','multiply') and left>right:left,right=right,left
        id_hash=hashlib.sha256(json.dumps([left,op,right],separators=(',',':')).encode()).hexdigest()
        if id_hash in seen:continue
        seen.add(id_hash)
        valid.append({'id':'expr_'+id_hash[:16],'left':left,'op':op,'right':right,
                      'expression_sha256':id_hash})
        if len(valid)>=MAX_CANDIDATES:break
    if not valid:raise ValueError('QWEN_ZERO_VALID_CAUSAL_EXPRESSIONS')
    return valid
def clip(x):
    return min(5.0,max(-5.0,x))
def combine(op,x,y):
    if op=='add':return x+y
    if op=='subtract':return x-y
    if op=='multiply':return x*y
    raise ValueError('UNKNOWN_FACTOR_OPERATOR')
def evaluated_samples(rows,expr,base):
    out=[]
    for i in range(80,len(rows)-HORIZON-1,SAMPLE_STRIDE):
        if any(rows[j+1][0]-rows[j][0]!=300 for j in range(i,i+HORIZON+1)):
            continue
        a=base.calc(expr['left'],rows,i)
        b=base.calc(expr['right'],rows,i)
        en=rows[i+1][1];ex=rows[i+HORIZON+1][1]
        ret=10000*(ex/en-1)
        if all(math.isfinite(x) for x in (a,b,ret)):
            out.append((a,b,ret,int(rows[i][0])))
    if len(out)<1200:raise ValueError('INSUFFICIENT_EXPRESSION_EVENTS')
    return out
def research_symbol(rows,expr,base):
    samples=evaluated_samples(rows,expr,base)
    a=int(len(samples)*.6);b=int(len(samples)*.8)
    train,val,previous=samples[:a],samples[a:b],samples[b:]
    if min(map(len,(train,val,previous)))<200:raise ValueError('INSUFFICIENT_EXPRESSION_SPLIT')
    means=[statistics.mean(s[n] for s in train) for n in (0,1)]
    stds=[statistics.pstdev(s[n] for s in train) for n in (0,1)]
    if min(stds)<=1e-12:raise ValueError('EXPRESSION_INPUT_VARIANCE_ZERO')
    def value(row):
        l=clip((row[0]-means[0])/stds[0]);r=clip((row[1]-means[1])/stds[1])
        return combine(expr['op'],l,r)
    train_values=[value(x) for x in train]
    mu=statistics.mean(train_values);sigma=statistics.pstdev(train_values)
    if sigma<=1e-12:raise ValueError('CONSTANT_EXPRESSION')
    # Signed correlation fit only on development segment; never optimize on validation/inspection.
    cov=sum((x-mu)*y for x,(_,_,y,_) in zip(train_values,train))/len(train)
    direction=1 if cov>0 else -1
    def evaluate(segment):
        selected=[]
        for row in segment:
            x=value(row)
            if abs(x-mu)<.55*sigma:continue
            side=direction*(1 if x>mu else -1)
            selected.append(side*row[2]-STRESS_BPS)
        if not selected:return {'observations':0,'net_mean_stress10_bps':None,'lower95_stress10_bps':None}
        mean=statistics.mean(selected)
        lower=mean-1.96*statistics.stdev(selected)/math.sqrt(len(selected)) if len(selected)>1 else None
        return {'observations':len(selected),'net_mean_stress10_bps':round(mean,5),
                'lower95_stress10_bps':round(lower,5) if lower is not None else None}
    return {'training_observations':len(train),'validation_observations':len(val),
       'previously_inspected_observations':len(previous),
       'train':evaluate(train),'validation':evaluate(val),'historical_inspected_not_fresh':evaluate(previous),
       'trained_input_means':means,'trained_input_stds':stds,
       'trained_expression_mean':mu,'trained_expression_std':sigma,
       'factor_direction_from_train':direction,'threshold_std':.55,
       'last_train_signal_m5':train[-1][3],
       'holdout_independent_for_promotion':False,
       'eligible_for_order_promotion':False,
       'prospective_evidence_count':0}
def main():
    import fcntl
    BASE.mkdir(parents=True,exist_ok=True,mode=0o750)
    with (BASE/'expression.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        q=read(QLIB,200000)
        if q['status']!='ISOLATED_QLIB_NATIVE_BROKER_DATA_READY' or q['dataset_series']!=29:
            raise ValueError('BROKER_QLIB_PROVENANCE_UNVERIFIED')
        spec=importlib.util.spec_from_file_location('trusted_broker_base_factors',str(SOURCE))
        base=importlib.util.module_from_spec(spec);spec.loader.exec_module(base)
        try:
            formulas=qwen_expressions()
        except (OSError,ValueError,KeyError,TypeError) as e:
            atomic(OUTPUT,{'schema':'abutron.rdq.bounded_expression_discovery.v1',
              'checked_at_utc':dt.datetime.now(dt.timezone.utc).isoformat(),
              'status':'QWEN_PROPOSALS_UNAVAILABLE_RETRY_LATER',
              'error_type':type(e).__name__,'orders_sent':0,'approved_models':0})
            print('RDQ_EXPR_RETRY_QWEN_UNAVAILABLE',type(e).__name__,'ORDERS',0)
            return
        report_models={}
        broker_source_hash=hashlib.file_digest(base.DB.open('rb'),'sha256').hexdigest()
        for symbol in base.SYMBOLS:
            rows=base.source_candles(symbol)
            report_models[symbol]={}
            for expr in formulas:
                try: report_models[symbol][expr['id']]=research_symbol(rows,expr,base)
                except (ValueError,OverflowError,ArithmeticError) as e:
                    report_models[symbol][expr['id']]={'status':'REJECTED','reason':str(e)[:100],
                     'eligible_for_order_promotion':False}
        valcount=sum(isinstance(row.get('validation',{}).get('lower95_stress10_bps'),(float,int)) and row['validation']['lower95_stress10_bps']>0 for m in report_models.values() for row in m.values())
        output={'schema':'abutron.rdq.bounded_expression_discovery.v1',
            'checked_at_utc':dt.datetime.now(dt.timezone.utc).isoformat(),
            'status':'QWEN_COMPOSED_FACTOR_RESEARCH_COMPLETED',
            'method':'SIGNED_PRICE_PRIMITIVES_AND_TYPED_ALLOWED_OPERATORS_NO_GENERATED_PYTHON',
            'official_upstream_rdagent_autonomous_loop':False,
            'qlib_authenticated_provider_ready':True,
            'qwen_model':MODEL,
            'qwen_generated_formulas':formulas,
            'broker_m5_source_sha256':broker_source_hash,
            'symbols':list(base.SYMBOLS),
            'training_fraction':.6,'validation_fraction':.2,
            'inspected_historical_fraction':.2,
            'sample_stride_bars':SAMPLE_STRIDE,'horizon_m5_bars':HORIZON,
            'hypothetical_cost_stress10_bps':STRESS_BPS,
            'historical_validation_positive_lower95_count':valcount,
            'model_results':report_models,
            'orders_sent':0,'approved_models':0,'actual_prospective_evidence':0,
            'new_broker_execution_authority':False}
        atomic(OUTPUT,output)
        if not EXPR_COHORT.is_file():
            cohort_models={}
            for symbol in base.SYMBOLS:
                cohort_models[symbol]={}
                for expr in formulas:
                    m=report_models[symbol][expr['id']]
                    if m.get('status')=='REJECTED':continue
                    version=hashlib.sha256(json.dumps([symbol,expr,m['trained_input_means'],m['trained_input_stds'],m['trained_expression_mean'],m['trained_expression_std'],m['factor_direction_from_train'],broker_source_hash],sort_keys=True).encode()).hexdigest()
                    cohort_models[symbol][expr['id']]={'model_version':version,'formula':expr,
                      'trained_input_means':m['trained_input_means'],
                      'trained_input_stds':m['trained_input_stds'],
                      'mean':m['trained_expression_mean'],'std':m['trained_expression_std'],
                      'threshold_std':.55,'direction':m['factor_direction_from_train'],
                      'last_train_signal_m5':m['last_train_signal_m5']}
            if all(len(z) for z in cohort_models.values()):
                atomic(EXPR_COHORT,{'schema':'abutron.rdq.immutable_expression_cohort.v1',
                    'frozen_at_utc':dt.datetime.now(dt.timezone.utc).isoformat(),
                    'qwen_generated_and_validated_grammar':True,
                    'discovery_report_sha256':hashlib.sha256(OUTPUT.read_bytes()).hexdigest(),
                    'broker_history_sha256':broker_source_hash,
                    'models':cohort_models,'execution_authority':False})
        print('RDQ_QWEN_COMPOSED_FACTORS','expressions',len(formulas),
          'symbol_models',sum(len(v) for v in report_models.values()),
          'validation_95_pass',valcount,'broker_orders',0)

if __name__=='__main__':main()
