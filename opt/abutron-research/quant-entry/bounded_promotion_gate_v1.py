#!/usr/bin/env python3
"""Mandatory model promotion evidence gate, decoupled from ongoing factor research.
Research may continue without any eligible strategy. Trading never uses an unverified model.
"""
from __future__ import annotations
import datetime as dt, hashlib, json, math, os, sqlite3, statistics, tempfile
from pathlib import Path

ROOT=Path('/var/lib/abutron-quant-first/rdagent-qwen-discovery')
COHORT=ROOT/'frozen-cohort-v1.json'
EVIDENCE=ROOT/'prospective.sqlite3'
FORWARD=ROOT/'forward-latest.json'
REPORT=ROOT/'promotion-latest.json'
MIN_N=200
BONFERRONI_Z=3.6

def read(p):
    if p.is_symlink() or not p.is_file() or p.stat().st_size><num>:raise ValueError('MODEL_PROVENANCE_NOT_VERIFIED')
    return json.loads(p.read_text())

def stats(samples):
    days={}
    for t,n5,n10 in samples:
        day=dt.datetime.fromtimestamp(t,dt.timezone.utc).date().isoformat()
        days.setdefault(day,[]).append((float(n5),float(n10)))
    byday5=[statistics.mean(x[0] for x in d) for d in days.values()]
    byday10=[statistics.mean(x[1] for x in d) for d in days.values()]
    def lower(vals):
        if len(vals)<2:return None
        return round(statistics.mean(vals)-BONFERRONI_Z*statistics.stdev(vals)/math.sqrt(len(vals)),5)
    return {'independent_nonoverlapping_matured':len(samples),'distinct_utc_days':len(days),
      'dayblock_lower95_familywise_stress5_bps':lower(byday5),
      'dayblock_lower95_familywise_stress10_bps':lower(byday10),
      'stress5_mean_bps':round(statistics.mean(x[1] for x in samples),5) if samples else None,
      'stress10_mean_bps':round(statistics.mean(x[2] for x in samples),5) if samples else None}

def atomic(data):
    if REPORT.is_symlink():raise ValueError('PROMOTION_REPORT_SYMLINK')
    fd,tmp=tempfile.mkstemp(prefix='.factor-gate-',dir=ROOT)
    try:
        with os.fdopen(fd,'w') as f:
            json.dump(data,f,indent=2,allow_nan=False);f.write('\n');f.flush();os.fsync(f.fileno())
        os.chmod(tmp,0o640);os.replace(tmp,REPORT)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)

def main():
    c=read(COHORT);f=read(FORWARD)
    if c['schema']!='abutron.quant.immutable_bounded_factor_cohort.v1' or not c['qwen_selection_verified']:
        raise ValueError('COHORT_UNTRUSTED')
    if f['schema']!='abutron.factor_discovery.causal_forward.v1':
        raise ValueError('FORWARD_SOURCE_UNTRUSTED')
    with sqlite3.connect('file:'+str(EVIDENCE)+'?mode=ro',uri=True,timeout=5) as db:
        db.execute('PRAGMA query_only=ON')
        if db.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise ValueError('PROSPECTIVE_LEDGER_CORRUPT')
        models={}
        for sym,proposals in c['models'].items():
            for factor,p in proposals.items():
                version=p['model_version']
                raw=db.execute("""select signal_m5,net5_bps,net10_bps FROM signals
                  WHERE symbol=? AND factor=? AND model_version=?
                  AND status='MATURED_MARKET_SHADOW'
                  ORDER BY signal_m5""",(sym,factor,version)).fetchall()
                bad=db.execute("""select count(*) FROM signals WHERE symbol=? AND factor=? AND model_version=?
                  AND status LIKE 'INVALID_%'""",(sym,factor,version)).fetchone()[0]
                e=stats(raw)
                lower5=e['dayblock_lower95_familywise_stress5_bps']
                lower10=e['dayblock_lower95_familywise_stress10_bps']
                statistical_pass=(e['independent_nonoverlapping_matured']>=MIN_N and
                  bad==0 and
                  lower5 is not None and lower10 is not None and lower5>0 and lower10>0)
                models[sym+'|'+factor]={**e,'model_version':version,'invalidated':bad,
                 'statistical_net_cost_gate_pass':statistical_pass,
                 'authenticated_actual_request_to_fill_costs_verified':False,
                 'broker_protected_demo_trade_validation_verified':False,
                 'mandatory_promotion_pass':False,
                 'reason':'NO_BROKER_EXECUTION_COST_AND_PROTECTED_DEMO_ATTESTATION' if statistical_pass else
                          'INSUFFICIENT_INDEPENDENT_PROSPECTIVE_POSITIVE_EDGE'}
    out={'schema':'abutron.factor_discovery.mandatory_promotion_gate.v1',
       'checked_at_utc':dt.datetime.now(dt.timezone.utc).isoformat(),
       'research_status':'ACTIVE_INDEPENDENT_OF_TRADING_PROMOTION',
       'order_route_status':'NO_VALIDATED_QUANT_MODEL_CAN_SEND_ORDERS',
       'model_cohort_sha256':hashlib.sha256(COHORT.read_bytes()).hexdigest(),
       'minimum_independent_nonoverlapping_outcomes_per_model':MIN_N,
       'minimum_utc_days':None,
       'fixed_14_day_wait_removed':True,
       'conservative_familywise_dayblock_lower_bound_z':BONFERRONI_Z,
       'research_candidate_models':len(models),
       'statistical_prospective_passes':sum(x['statistical_net_cost_gate_pass'] for x in models.values()),
       'models_approved_for_trading':0,
       'mandatory_promotion_condition':'NET_EDGE_AND_REAL_BROKER_COST_AND_PROTECTED_DEMO_FILL_AUDIT',
       'full_upstream_rdagent_q_loop_connected':False,
       'new_order_authority':False,'orders_sent':0,'risk_limits_modified':False,
       'legacy_six_retired_from_new_6207_intent_eligibility':True,
       'models':models}
    atomic(out)
    print('MANDATORY_FACTOR_PROMOTION','models',len(models),'statistical_passes',out['statistical_prospective_passes'],'trading_approvals',0,'research_continues',True)

if __name__=='__main__':main()
