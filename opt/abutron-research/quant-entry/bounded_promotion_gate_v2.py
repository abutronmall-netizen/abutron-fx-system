#!/usr/bin/env python3
"""ABUTRON quantitative promotion V2 — evidence-driven stages, never perpetual hard-coded deny.
Research never stops when no strategy qualifies. DEMO pilot requires independently
positive prospective edge; autonomous DEMO requires additional authenticated native fill
audit linked to this exact frozen model version. Does not send orders or change switches.
"""
from __future__ import annotations
import datetime as dt,hashlib,json,math,os,sqlite3,stat,statistics,tempfile
import abutron_anytime_edge_v1 as anytime
from pathlib import Path

ROOT=Path('/var/lib/abutron-quant-first/rdagent-qwen-discovery')
BASE=ROOT/'frozen-cohort-v1.json'
COMPOUND=ROOT/'expression-frozen-cohort-v1.json'
FORWARD=ROOT/'forward-latest.json'
EVIDENCE=ROOT/'prospective.sqlite3'
OUTPUT=ROOT/'promotion-latest.json'
PILOT=ROOT/'pilot-candidate-allowlist.json'
RISK=Path('/etc/abutron/optionc-live-010.json')
AUDIT=Path('/var/lib/abutron-quant-first/prospective-execution-audit-readiness-v1.json')
MODEL_FILLS=ROOT/'broker-verified-model-fills'
MODEL_FILL_LEDGER=ROOT/'verified-native-model-fills.sqlite3'
NATIVE_COST_REPORT=Path('/var/lib/abutron-native-forward-cost/latest.json')
NATIVE_COST_FREEZE=Path('/var/lib/abutron-native-forward-cost/immutable-research-start.json')
NATIVE_COST_LEDGER=Path('/var/lib/abutron-native-forward-cost/shadow-native-cost.sqlite3')
NATIVE_SEQ_POLICY=Path('/var/lib/abutron-native-forward-cost/sequential-policy-v1.json')

# No fixed 200-sample wait; anytime familywise evidence replaces count target.
MIN_BROKER_MODEL_FILLS=30
DAYBLOCK_Z=3.6
SYMBOLS={'Volatility '+z+' Index.0' for z in ('10','25','50','75','100')}

def iso_now():return dt.datetime.now(dt.timezone.utc)
def read(p,limit=<num>,private=False):
    st=p.lstat()
    if not stat.S_ISREG(st.st_mode) or not 1<=st.st_size<limit or (private and (st.st_uid!=0 or st.st_mode&0o077)):
        raise ValueError('UNTRUSTED_OR_NONPRIVATE_SOURCE '+p.name)
    return json.loads(p.read_text())
def sha(p):return hashlib.file_digest(p.open('rb'),'sha256').hexdigest()
def atom(p,x):
    if p.is_symlink():raise ValueError('REPORT_SYMLINK')
    fd,tmp=tempfile.mkstemp(dir=ROOT,prefix='.promotion-v2-')
    try:
        with os.fdopen(fd,'w') as f:
            json.dump(x,f,indent=2,allow_nan=False,sort_keys=True);f.write('\n');f.flush();os.fsync(f.fileno())
        os.chmod(tmp,0o640);os.replace(tmp,p)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
def load_cohorts():
    c=read(BASE)
    if c.get('schema')!='abutron.quant.immutable_bounded_factor_cohort.v1' or c.get('qwen_selection_verified') is not True:
        raise ValueError('BASIC_COHORT_UNTRUSTED')
    cohorts=[('BASE',c)]
    if COMPOUND.exists():
        e=read(COMPOUND)
        if e.get('schema')!='abutron.rdq.immutable_expression_cohort.v1' or e.get('qwen_generated_and_validated_grammar') is not True or e.get('execution_authority') is not False:
            raise ValueError('EXPRESSION_COHORT_UNTRUSTED')
        cohorts.append(('QWEN_COMPOSED',e))
    ids=set()
    for _,entry in cohorts:
        if set(entry.get('models',{}))!=SYMBOLS:raise ValueError('COHORT_BROKER_UNIVERSE_INVALID')
        for symbol,items in entry['models'].items():
            for factor,params in items.items():
                ident=(symbol,factor,params.get('model_version'))
                v=params.get('model_version')
                if ident in ids or not isinstance(v,str) or len(v)!=64 or any(z not in '0123456789abcdef' for z in v):
                    raise ValueError('MODEL_DUPLICATE_OR_UNVERSIONED')
                ids.add(ident)
    return cohorts

def forward_stats(records):
    days={}
    for t,a,b in records:
        if not isinstance(t,int) or not all(isinstance(x,(float,int)) and math.isfinite(x) for x in (a,b)):
            raise ValueError('PROSPECTIVE_RECORD_INVALID')
        day=dt.datetime.fromtimestamp(t,dt.timezone.utc).date().isoformat()
        days.setdefault(day,[]).append((a,b))
    n=len(records)
    def conservative(index):
        vals=[statistics.mean(x[index] for x in z) for z in days.values()]
        if len(vals)<2:return None
        return statistics.mean(vals)-DAYBLOCK_Z*statistics.stdev(vals)/math.sqrt(len(vals))
    lo5=conservative(0);lo10=conservative(1)
    seq=anytime.evaluate([z[2] for z in records])
    return {'nonoverlapping_observations':n,'distinct_utc_days':len(days),**seq,
       'familywise_dayblock_lower_95_net5_bps':round(lo5,5) if lo5 is not None else None,
       'familywise_dayblock_lower_95_net10_bps':round(lo10,5) if lo10 is not None else None,
       'mean_shadow_net10_bps':round(statistics.mean([z[2] for z in records]),5) if n else None}

def policy_verified():
    p=read(RISK,30000,private=False)
    return p.get('demo_only') is True and p.get('risk_budget_pct_per_trade')==0.1 and p.get('portfolio_ceiling_pct')==20 and len(p.get('deriv_connection_allowlist',[]))==1
def auditor_verified():
    try:
        p=read(AUDIT,<num>)
        age=(iso_now()-dt.datetime.fromisoformat(p['checked_at_utc'].replace('Z','+00:00'))).total_seconds()
        good=(p.get('schema')=='abutron.apex.execution_evidence.readonly.v2'
         and p.get('account_suffix')=='6207' and 0<=age<=600
         and p.get('active_ea_audit_hook_verified') is True
         and p.get('client_created_timestamp_logging_verified') is True
         and p.get('mt5_requested_price_logging_verified') is True
         and p.get('orders_submitted_by_audit')==0)
        return p if good else None
    except (OSError,ValueError,KeyError,TypeError):
        return None
def model_fill_verified(version,cohort_digest,auditor):
    if auditor is None:return False
    proof=MODEL_FILLS/(version+'.json')
    try:
        p=read(proof,120000,private=True)
    except (OSError,ValueError,KeyError,TypeError):
        return False
    if (p.get('schema')!='abutron.quant.broker_verified_model_fills.v1'
      or p.get('broker')!='Deriv' or p.get('environment')!='DEMO'
      or p.get('account_suffix')!='6207'
      or p.get('model_version')!=version or p.get('cohort_digest')!=cohort_digest
      or p.get('verification_method')!='INDEPENDENT_NATIVE_BROKER_RECEIPT_RECONCILIATION'
      or p.get('actual_client_requested_price_and_fill_linked') is not True
      or p.get('all_positions_protected') is not True
      or p.get('actual_commission_and_spread_verified') is not True
      or p.get('native_request_receipt_source_sha256') is None
      or not isinstance(p.get('native_request_receipt_source_sha256'),str)
      or len(p['native_request_receipt_source_sha256'])!=64):
        return False
    n=p.get('model_linked_protected_receipt_count')
    if type(n) is not int or n<MIN_BROKER_MODEL_FILLS:
        return False
    # Current EA proof must be fresh, while historical authenticated native
    # fills are retained by an append-only archive across MT5 restarts.
    # Never equate the last-50 current-session audit count with lifetime fills.
    if auditor.get('audit_capability_status')!='FRESH_NATIVE_AUDIT_EA_READY':
        return False
    try:
        with sqlite3.connect('file:'+str(MODEL_FILL_LEDGER)+'?mode=ro',uri=True,timeout=5) as db:
            db.execute('PRAGMA query_only=ON')
            if db.execute('PRAGMA quick_check').fetchone()[0]!='ok':return False
            rows=db.execute('''SELECT signal_key,broker_deal,native_evidence_sha256,adverse_slippage_bps
                   FROM verified_fills WHERE model_version=? AND source_cohort_sha256=?
                   ORDER BY signal_key''',(version,cohort_digest)).fetchall()
    except (OSError,sqlite3.Error):
        return False
    if len(rows)!=n or not all(isinstance(r[3],(float,int)) and math.isfinite(r[3]) for r in rows):
        return False
    digest=hashlib.sha256(json.dumps([(r[0],r[1],r[2]) for r in rows],
                            separators=(',',':')).encode()).hexdigest()
    if digest!=p['native_request_receipt_source_sha256']:
        return False
    observed=sorted(max(0.,r[3]) for r in rows)
    p95=round(observed[math.ceil(.95*len(observed))-1],7)
    return (type(p.get('adverse_slippage_p95_bps')) in (float,int)
        and math.isfinite(p['adverse_slippage_p95_bps'])
        and abs(p['adverse_slippage_p95_bps']-p95)<1e-5
        and 0<=p95<=10)

def authenticated_native_shadow_cost_passes():
    # This check is research-only and makes promotion strictly harder. An
    # observable native bid/ask forward edge is required in addition to public
    # quote shadows. There is no order authority here.
    import time
    import abutron_native_forward_cost_v1 as native
    report=read(NATIVE_COST_REPORT,<num>)
    frozen=read(NATIVE_COST_FREEZE,110000)
    policy=read(NATIVE_SEQ_POLICY,110000)
    if (policy.get('schema')!='abutron.native.cost.forward.sequential_policy.v1'
        or policy.get('fixed_policy')!=anytime.precommit()
        or policy.get('native_outcomes_at_registration')!=0
        or policy.get('execution_authority') is not False
        or policy.get('original_freeze_sha256')!=sha(NATIVE_COST_FREEZE)
        or policy.get('model_cohort_hashes')!={BASE.name:sha(BASE),COMPOUND.name:sha(COMPOUND)}
        or report.get('sequential_pre_registration_sha256')!=sha(NATIVE_SEQ_POLICY)
        or report.get('sequential_pre_registration_validated') is not True
        or report.get('sequential_method')!=anytime.METHOD
        or report.get('sequential_familywise_anytime_evalue_required') is not True):
        raise ValueError('ANYTIME_SEQUENTIAL_PRECOMMIT_PROOF_INVALID')

    if (report.get('schema')!='abutron.native.cost.forward.shadow.v1'
        or report.get('status')!='FORWARD_NATIVE_QUOTE_COST_RESEARCH_NO_EXECUTION'
        or report.get('native_quote_source')!='broker_authenticated_CopyTicksRange'
        or report.get('broker_native_bid_ask_observed') is not True
        or report.get('actual_broker_commission_fee_swap_p95_used_as_shadow_reference') is not True
        or report.get('execution_authority') is not False
        or report.get('new_broker_orders_submitted')!=0
        or report.get('auto_trading_authorized') is not False
        or report.get('total_research_models')!=35
        or report.get('frozen_at_utc')!=frozen.get('frozen_at_utc')
        or frozen.get('schema')!='abutron.native.cost.forward.freeze.v1'
        or frozen.get('execution_authority') is not False
        or frozen.get('cohort_hashes')!={BASE.name:sha(BASE),COMPOUND.name:sha(COMPOUND)}):
        raise ValueError('NATIVE_QUOTE_COST_COHORT_OR_AUTHORITY_INVALID')
    checked=dt.datetime.fromisoformat(report['checked_at_utc'].replace('Z','+00:00'))
    age=(iso_now()-checked).total_seconds()
    if not 0<=age<=390:
        raise ValueError('NATIVE_QUOTE_COST_RESEARCH_STALE')
    with sqlite3.connect('file:'+str(NATIVE_COST_LEDGER)+'?mode=ro',uri=True,timeout=9) as db:
        db.execute('PRAGMA query_only=ON')
        if db.execute('PRAGMA quick_check').fetchone()[0]!='ok':
            raise ValueError('NATIVE_QUOTE_COST_LEDGER_CORRUPT')
        raw=db.execute('''SELECT symbol,factor,model_version,future_entry_m5,
             future_exit_m5,shadow_net5_bps,shadow_net10_bps FROM outcomes''').fetchall()
    if len(raw)!=report.get('total_immutable_shadow_outcomes'):
        raise ValueError('NATIVE_QUOTE_COST_JOURNAL_COUNT_MISMATCH')
    grouped={}
    for sym,fac,version,start,end,net5,net10 in raw:
        grouped.setdefault((sym,fac,version),[]).append((start,end,net5,net10))
    models={}
    for item in report.get('models',[]):
        key=(item.get('symbol'),item.get('factor'),item.get('model_version'))
        if len(key)!=3 or key in models:
            raise ValueError('NATIVE_QUOTE_COST_DUPLICATE_OR_UNVERSIONED')
        reference=native.model_summary(grouped.get(key,[]))
        if any(item.get(prop)!=value for prop,value in reference.items()):
            raise ValueError('NATIVE_QUOTE_COST_STATISTICS_DONT_MATCH_JOURNAL')
        models[key]=reference['cost_adjusted_native_shadow_statistical_pass']
    expected={(sym,factor,p['model_version'])
        for cohort in load_cohorts() for sym,items in cohort[1]['models'].items()
        for factor,p in items.items()}
    if set(models)!=expected or len(models)!=35:
        raise ValueError('NATIVE_QUOTE_COST_MODEL_SET_DRIFT')
    return models


def decide(metrics,invalid,policy_ok,actual_fill_pass):
    lower5=metrics['familywise_dayblock_lower_95_net5_bps']
    lower10=metrics['familywise_dayblock_lower_95_net10_bps']
    # No calendar-day threshold: the statistical lower bound is the evidence gate.
    # forward_stats returns None when there are insufficient independent day blocks.
    stat_ok=(invalid==0
       and metrics['distinct_utc_days']>=anytime.MIN_DISTINCT_UTC_DAYS
       and metrics.get('one_sided_familywise_bounded_utility_pass') is True
       and metrics.get('one_sided_familywise_evalue_log',-1.)>=round(anytime.LOG_E_THRESHOLD,8)
       and metrics.get('mean_shadow_net10_bps') is not None
       and metrics['mean_shadow_net10_bps']>0
       and lower5 is not None and lower10 is not None and lower5>0 and lower10>0)
    # The pilot gate is OPEN to independently positive candidates; it is not
    # dependent on a model-specific fill sample which cannot exist before its first pilot.
    demo_pilot=bool(stat_ok and policy_ok)
    auto_demo=bool(demo_pilot and actual_fill_pass)
    status=('DEMO_AUTO_MODEL_EVIDENCE_APPROVED' if auto_demo else
      'DEMO_PILOT_RESEARCH_ELIGIBLE_NO_ORDER_APPROVAL' if demo_pilot else
      'RESEARCH_COLLECTING_POSITIVE_EDGE_EVIDENCE')
    return stat_ok,demo_pilot,auto_demo,status

def main():
    cohorts=load_cohorts()
    f=read(FORWARD)
    if f.get('schema')!='abutron.factor_discovery.causal_forward.v1' or f.get('no_automatic_order_authority') is not True:
        raise ValueError('FORWARD_RESEARCH_PROOF_INVALID')
    if f.get('model_count')!=sum(len(m) for _,cohort in cohorts for m in cohort['models'].values()):
        raise ValueError('FORWARD_COHORT_INCOMPLETE')
    native_shadow_passes=authenticated_native_shadow_cost_passes()
    policy_ok=policy_verified()
    audit=auditor_verified()
    models={}
    pilots=[]
    with sqlite3.connect('file:'+str(EVIDENCE)+'?mode=ro',uri=True,timeout=6) as c:
        c.execute('PRAGMA query_only=ON')
        if c.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise ValueError('FORWARD_PROSPECTIVE_DB_INTEGRITY')
        for kind,cohort in cohorts:
            chash=sha(BASE if kind=='BASE' else COMPOUND)
            for sym,rows in cohort['models'].items():
                for factor,p in rows.items():
                    version=p['model_version']
                    found=c.execute("""SELECT signal_m5,net5_bps,net10_bps FROM signals WHERE symbol=? AND factor=?
                      AND model_version=? AND status='MATURED_MARKET_SHADOW' ORDER BY signal_m5""",
                     (sym,factor,version)).fetchall()
                    rejected=c.execute("""SELECT COUNT(*) FROM signals WHERE symbol=? AND factor=? AND model_version=?
                        AND status LIKE 'INVALID_%'""",(sym,factor,version)).fetchone()[0]
                    # Forward writer guarantees every recorded signal uses a 7-bar cooldown and 6-bar hold.
                    if any(found[j+1][0]-found[j][0]<7*300 for j in range(len(found)-1)):
                        raise ValueError('OVERLAPPING_OR_DUPLICATE_FORWARD_EVENTS')
                    numbers=forward_stats(found)
                    fill_ok=model_fill_verified(version,chash,audit)
                    stat_ok,pilot_ok,auto_demo,status=decide(numbers,rejected,policy_ok,fill_ok)
                    native_pass=native_shadow_passes[(sym,factor,version)]
                    if not native_pass:
                        # Public-price research alone cannot authorize a pilot.
                        pilot_ok=False
                        auto_demo=False
                        status='RESEARCH_AWAITING_POSITIVE_NATIVE_BID_ASK_COST_EVIDENCE'

                    k=sym+'|'+factor
                    models[k]={**numbers,'cohort':kind,'cohort_sha256':chash,'model_version':version,
                        'invalidated_samples':rejected,'prospective_positive_edge_verified':stat_ok,
                        'public_shadow_sequential_evidence_pass':numbers['one_sided_familywise_bounded_utility_pass'],
                        'native_bid_ask_cost_shadow_statistical_pass':native_pass,
                        'pilot_research_eligible':pilot_ok,'model_specific_protected_fills_verified':fill_ok,
                        'model_auto_demo_evidence_approved':auto_demo,'status':status,
                        'independent_broker_slippage_distribution_still_needed':not fill_ok}
                    if pilot_ok:pilots.append({'symbol':sym,'factor':factor,'model_version':version,
                       'cohort_sha256':chash,'research_gate':'PROSPECTIVE_POSITIVE_EDGE',
                       'execution_authority':False})
    report={'schema':'abutron.factor_discovery.mandatory_promotion_gate.v2',
      'checked_at_utc':iso_now().isoformat(),
      'status':'OPERATING_RESEARCH_AND_DYNAMIC_PROMOTION_GATE',
      'research_continues_if_no_model_approved':True,
      'time_preserved_even_without_fills':True,
      'research_candidate_models':len(models),
      'minimum_nonoverlapping_forward_samples_per_model':None,
      'sequential_stopping_method':anytime.METHOD,
      'sequential_bounded_utility_familywise_alpha':anytime.FAMILYWISE_ALPHA,
      'sequential_evalue_boundary_log':round(anytime.LOG_E_THRESHOLD,8),
      'fixed_200_sample_wait_removed':True,
      'minimum_distinct_utc_days':None,
      'fixed_14_day_wait_removed':True,
      'minimum_model_matched_broker_fills_for_automated_demo':MIN_BROKER_MODEL_FILLS,
      'cost_stress_scenarios_bps':[5,10],
      'native_bid_ask_and_historical_broker_cash_cost_required_for_pilot':True,
      'native_cost_stress_statistical_passes':sum(native_shadow_passes.values()),
      'familywise_dayblock_z':DAYBLOCK_Z,
      'demo_risk_policy_verified':policy_ok,
      'broker_auditor_fresh_and_native_proof_ready':audit is not None,
      'statistical_prospective_passes':sum(m['prospective_positive_edge_verified'] for m in models.values()),
      'pilot_research_eligible_count':len(pilots),
      'auto_demo_model_evidence_approved_count':sum(m['model_auto_demo_evidence_approved'] for m in models.values()),
      'order_router_integrated_and_approved':False,
      'broker_orders_submitted_by_gate':0,'client_auto_switch_modified':False,
      'position_or_risk_modified':False,
      'production_trading_enabled_by_gate':False,
      'model_cohorts_sha256':{kind:sha(BASE if kind=='BASE' else COMPOUND) for kind,_ in cohorts},
      'models':models}
    allow={'schema':'abutron.quant.demo_pilot_research_candidates.v1',
       'checked_at_utc':report['checked_at_utc'],
       'source_promotion_report_sha256':None,
       'proposals':pilots,
       'orders_enabled':False,'approved_for_native_order_submission':False}
    atom(OUTPUT,report)
    allow['source_promotion_report_sha256']=sha(OUTPUT)
    atom(PILOT,allow)
    print('PROMOTION_V2_DYNAMIC','models',len(models),
        'prospective_pass',report['statistical_prospective_passes'],
        'pilot_research_candidates',len(pilots),
        'auto_demo_model_proof',report['auto_demo_model_evidence_approved_count'],
        'orders',0)

if __name__=='__main__':main()
