#!/usr/bin/env python3
"""ABUTRON quant-to-native model identity bridge — inspection and preflight only.
A frozen model may enter this bridge ONLY if the independent mandatory V2 gate
attests matching model-specific real broker fills and positive forward evidence.
NO customer order, MT5 file write, native queue, or enable switch can be emitted here.
"""
from __future__ import annotations
import datetime as dt,hashlib,json,os,re,sqlite3,tempfile,time
from pathlib import Path

ROOT=Path('/var/lib/abutron-quant-first/rdagent-qwen-discovery')
PROMOTION=ROOT/'promotion-latest.json'
COHORT=ROOT/'frozen-cohort-v1.json'
EXPR=ROOT/'expression-frozen-cohort-v1.json'
FORWARD=ROOT/'forward-latest.json'
DB=ROOT/'prospective.sqlite3'
OUT=ROOT/'native-bridge-latest.json'
RISK=Path('/etc/abutron/optionc-live-010.json')
CRMDB=Path('/var/lib/apex-signup/accounts.sqlite3')
BROKER=Path('/var/lib/apex/operator-live/native-market.json')
CID='d6fc2524ec373b8d1bc278a8be3ec635'
REGEX=re.compile(r'^[0-9a-f]{64}$')
def clock():return dt.datetime.now(dt.timezone.utc)
def read(p,limit=<num>):
    if p.is_symlink() or not p.is_file() or not 0<p.stat().st_size<limit:raise ValueError('PROOF_MISSING_OR_UNTRUSTED')
    return json.loads(p.read_text())
def age(doc,now):
    stamp=dt.datetime.fromisoformat((doc.get('checked_at_utc') or doc.get('generated_at_utc')).replace('Z','+00:00'))
    if stamp.tzinfo is None:return float('inf')
    return (now-stamp).total_seconds()
def sha(p):return hashlib.file_digest(p.open('rb'),'sha256').hexdigest()
def publish(doc):
    if OUT.is_symlink():raise ValueError('BRIDGE_SYMLINK')
    fd,tmp=tempfile.mkstemp(dir=ROOT,prefix='.quant-native-bridge-')
    try:
        with os.fdopen(fd,'w') as f:json.dump(doc,f,indent=2,allow_nan=False,sort_keys=True);f.write('\n');f.flush();os.fsync(f.fileno())
        os.chmod(tmp,0o640);os.replace(tmp,OUT)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)

def run():
    now=clock();timestamp=now.timestamp()
    gate=read(PROMOTION)
    if gate.get('schema')!='abutron.factor_discovery.mandatory_promotion_gate.v2' or gate.get('status')!='OPERATING_RESEARCH_AND_DYNAMIC_PROMOTION_GATE' or not -15<=age(gate,now)<=390:
        raise ValueError('PROMOTION_GATE_UNTRUSTED_OR_STALE')
    if gate.get('production_trading_enabled_by_gate') is not False or gate.get('broker_orders_submitted_by_gate')!=0:
        raise ValueError('PROMOTION_HAS_ORDER_AUTHORITY')
    forward=read(FORWARD)
    if forward.get('schema')!='abutron.factor_discovery.causal_forward.v1' or not -15<=age(forward,now)<=180:
        raise ValueError('CAUSAL_FORWARD_JOURNAL_STALE')
    if forward.get('no_automatic_order_authority') is not True:
        raise ValueError('FORWARD_GAINED_ORDER_AUTHORITY')
    c=read(COHORT);e=read(EXPR)
    valid_versions={}
    for kind,doc,p in (('BASE',c,COHORT),('QWEN_COMPOSED',e,EXPR)):
        if kind=='BASE' and doc.get('schema')!='abutron.quant.immutable_bounded_factor_cohort.v1':
            raise ValueError('BASE_COHORT_INVALID')
        if kind=='QWEN_COMPOSED' and doc.get('schema')!='abutron.rdq.immutable_expression_cohort.v1':
            raise ValueError('EXPR_COHORT_INVALID')
        if gate.get('model_cohorts_sha256',{}).get(kind)!=sha(p):
            raise ValueError('FROZEN_COHORT_HASH_DIFFERENT_FROM_GATE')
        for sym,items in doc.get('models',{}).items():
            for factor,model in items.items():
                v=model.get('model_version')
                if not isinstance(v,str) or not REGEX.fullmatch(v):raise ValueError('UNVERSIONED_QUANT_MODEL')
                valid_versions[sym+'|'+factor]=(v,kind)
    if len(valid_versions)!=gate.get('research_candidate_models') or len(valid_versions)!=forward.get('model_count'):
        raise ValueError('QUANT_COHORT_OR_FORWARD_COUNT_MISMATCH')
    policy=read(RISK)
    if not (policy.get('demo_only') is True and policy.get('risk_budget_pct_per_trade')==0.1 and policy.get('portfolio_ceiling_pct')==20 and CID in policy.get('deriv_connection_allowlist',[])):
        raise ValueError('DERIV_DEMO_RISK_OR_ACCOUNT_ALLOWLIST_INVALID')
    with sqlite3.connect('file:'+str(CRMDB)+'?mode=ro',uri=True,timeout=6) as db:
        db.execute('PRAGMA query_only=ON')
        acc=db.execute("select broker,environment,broker_server,status,account_reference from apex_mt5_connections where id=?",(CID,)).fetchone()
    if not acc or acc[:4]!=('Deriv','DEMO','Deriv-Demo','CONNECTED') or not str(acc[4]).endswith('6207'):
        raise ValueError('DERIV_DEMO_ACCOUNT_NOT_CONNECTED')
    market=read(BROKER,<num>)
    if market.get('source')!='Deriv DEMO MT5' or market.get('execution_enabled') is not False or not -15<=age(market,now)<=160:
        raise ValueError('NATIVE_BROKER_MARKET_SOURCE_UNTRUSTED')
    approved={}
    pilot_count=0
    for k,m in gate['models'].items():
        v,kind=valid_versions[k]
        if v!=m.get('model_version') or kind!=m.get('cohort'):
            raise ValueError('MODEL_VERSION_MISMATCH')
        if m.get('pilot_research_eligible') is True:pilot_count+=1
        if m.get('model_auto_demo_evidence_approved') is True:
            if m.get('prospective_positive_edge_verified') is not True or m.get('model_specific_protected_fills_verified') is not True:
                raise ValueError('BROKER_MODEL_EVIDENCE_NOT_COHERENT')
            approved[k]=v
    candidates=[]
    if approved:
        with sqlite3.connect('file:'+str(DB)+'?mode=ro',uri=True,timeout=6) as db:
            db.execute('PRAGMA query_only=ON')
            upcoming=db.execute("""SELECT symbol,factor,model_version,signal_m5,first_observed_utc,
               future_entry_m5,side,signal_bar_sha FROM signals WHERE status='WAITING'
               AND future_entry_m5>? AND future_entry_m5<=? ORDER BY future_entry_m5,symbol,factor""",
               (int(timestamp),int(timestamp)+300)).fetchall()
        for sym,factor,v,bar,first,entry,side,digest in upcoming:
            if approved.get(sym+'|'+factor)!=v:continue
            try:first_epoch=dt.datetime.fromisoformat(first.replace('Z','+00:00')).timestamp()
            except (TypeError,ValueError):continue
            if (side not in ('BUY','SELL') or not REGEX.fullmatch(digest) or
                not bar%300==0 or not entry%300==0 or
                not bar+300<=first_epoch<entry or
                not 0<entry-timestamp<=300):continue
            candidates.append({'symbol':sym,'factor':factor,'model_version':v,
                'source_signal_m5_start_utc':bar,'first_observed_utc':first,
                'planned_future_entry_m5':entry,'side':side,
                'source_signal_bar_sha256':digest,'account_suffix':'6207',
                'native_order_authority':False})
    safe=[]
    for cand in candidates:
        at=[p for p in candidates if p['symbol']==cand['symbol'] and p['planned_future_entry_m5']==cand['planned_future_entry_m5']]
        if len({p['side'] for p in at})==1 and cand not in safe:
            safe.append(cand)
    report={'schema':'abutron.quant.native_bridge.readonly.v1',
       'checked_at_utc':now.isoformat(),
       'status':'STAGED_FOR_NATIVE_ROUTER_PILOT_VALIDATION' if safe else 'WAITING_FOR_INDEPENDENTLY_PROMOTED_QUANT_MODELS',
       'broker':'Deriv','environment':'DEMO','account_suffix':'6207',
       'risk_percent_per_trade_unchanged':.1,'portfolio_ceiling_percent_unchanged':20,
       'frozen_models':len(valid_versions),'research_pilot_eligible_models':pilot_count,
       'fully_broker_evidence_approved_models':len(approved),
       'publication_candidates':safe,
       'gate_report_sha256':sha(PROMOTION),
       'forward_report_sha256':sha(FORWARD),
       'source_cohort_hashes':gate['model_cohorts_sha256'],
       'client_switch_modified':False,
       'existing_positions_modified':False,
       'native_request_file_written':False,'orders_submitted':0,
       'automatic_order_submission_authorized_by_this_bridge':False,
       'native_router_integration_state':'MODEL_HASH_AND_SIGNAL_IDENTITY_LINKED_PREORDER_ONLY'}
    publish(report)
    print('QUANT_NATIVE_PREFLIGHT','frozen',len(valid_versions),'pilot',pilot_count,
       'broker_approved',len(approved),'staged',len(safe),'orders',0)
if __name__=='__main__':run()
