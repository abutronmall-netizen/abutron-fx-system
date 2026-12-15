#!/usr/bin/env python3
"""ABUTRON read-only, fail-closed quantitative acceptance status V1.

This audit has no broker order or switch authority. Result says whether the
research and existing risk/execution machinery are functioning; it does not
certify model profitability, live trades, or disaster recovery.
"""
from __future__ import annotations
import argparse,datetime as dt,hashlib,json,os,sqlite3,stat,subprocess,tempfile
from pathlib import Path
BASE=Path('/var/lib/abutron-quant-first/rdagent-qwen-discovery')
WORKBENCH=Path('/var/lib/abutron-quant-first/strategy-workbench-v1')
TICK=Path('/var/lib/abutron-quant-first/tick-intelligence/latest.json')
PUBLIC_SPOT=Path('/var/lib/abutron-public-spot-research/latest-report.json')
FEED=Path('/var/lib/apex-client-feed/d6fc2524ec373b8d1bc278a8be3ec635.json')
TA=Path('/var/lib/abutron-tradingagents-quant-advisory/latest.json')
RISK=Path('/etc/abutron/optionc-live-010.json')
AUDIT=Path('/var/lib/abutron-quant-first/prospective-execution-audit-readiness-v1.json')
CONNECTION='d6fc2524ec373b8d1bc278a8be3ec635'
DB=Path('/var/lib/apex-signup/accounts.sqlite3')
TIMERS=('abutron-bounded-factor-forward.timer',
'abutron-bounded-promotion-gate.timer',
'abutron-quant-deriv-demo-dispatch.timer',
'abutron-6207-native-activation-ack.timer',
'abutron-tradingagents-quant-advisory.timer',
'abutron-apex-native-reconcile-only.timer',
'abutron-6207-native-execution-audit.timer',
'abutron-quant-model-fill-audit.timer')

def read(path,limit=3_000_000):
 s=path.lstat()
 if not stat.S_ISREG(s.st_mode) or s.st_size<=0 or s.st_size>=limit:raise ValueError('UNTRUSTED_REPORT')
 return json.loads(path.read_text())
def age(doc,field='checked_at_utc'):
 t=dt.datetime.fromisoformat(str(doc[field]).replace('Z','+00:00'))
 return round((dt.datetime.now(dt.timezone.utc)-t).total_seconds(),1)
def timer_ok(name):
 out=subprocess.run(['systemctl','is-active','--quiet',name],timeout=8)
 return out.returncode==0
def service_ok(name):
 out=subprocess.run(['systemctl','show',name,'--property=Result','--property=ExecMainStatus'],
                    text=True,capture_output=True,timeout=8)
 return out.returncode==0 and 'Result=success' in out.stdout and 'ExecMainStatus=0' in out.stdout
def fresh(doc,seconds):return -15<=age(doc)<=seconds
def inspect():
 checks={}
 g=read(BASE/'promotion-latest.json')
 f=read(BASE/'forward-latest.json')
 e=read(BASE/'tradingagents-quant-executor-latest.json')
 a=read(TA)
 broker=read(FEED)
 risk=read(RISK)
 audit=read(AUDIT)
 fill=read(BASE/'model-broker-fill-attribution-latest.json')
 tick=read(TICK)
 public=read(PUBLIC_SPOT)
 for name in TIMERS:checks['timer_'+name]=timer_ok(name)
 for name in ('abutron-tradingagents-quant-advisory.service',
              'abutron-bounded-factor-forward.service',
              'abutron-bounded-promotion-gate.service',
              'abutron-quant-deriv-demo-dispatch.service',
              'abutron-apex-native-reconcile-only.service',
              'abutron-6207-native-execution-audit.service',
              'abutron-quant-model-fill-audit.service'):
  checks['service_'+name]=service_ok(name)
 # A run with zero eligible groups is healthy idle, not a failed inference.
 # A run that actually reviewed a group must report an authenticated completion.
 # The advisory scheduler can have N eligible groups already completed/cached;
 # on that pass there is no fresh review and no pending work. Do not flag this
 # as a model failure merely because "prospective_groups_available" is nonzero.
 idle=(a.get('last_review_status') is None
       and a.get('pending_reviews')==0
       and a.get('reviewed_this_run')==0)
 completed=(a.get('last_review_status')=='ADVISORY_COMPLETED')
 checks['tradingagents_cycle_healthy_or_legitimately_idle']=(
  a.get('status')=='ADVISORY_RUNNING' and a.get('model')=='qwen2.5:1.5b-instruct'
  and (idle or completed) and fresh(a,300))
 checks['tradingagents_no_direct_order_authority']=a.get('no_direct_broker_orders') is True and a.get('orders_sent')==0
 checks['causal_research_fresh']=f.get('model_count')==35 and fresh(f,240)
 checks['model_universe_consistency']=g.get('research_candidate_models')==f.get('model_count')
 checks['promotion_fresh']=fresh(g,650)
 checks['14day_calendar_removed']=g.get('fixed_14_day_wait_removed') is True and g.get('minimum_distinct_utc_days') is None
 checks['sequential_anytime_and_native_cost_guard_retained']=(
  g.get('minimum_nonoverlapping_forward_samples_per_model') is None and
  g.get('fixed_200_sample_wait_removed') is True and
  g.get('sequential_stopping_method')=='BOUNDED_UTILITY_MIXTURE_SUPERMARTINGALE_V1' and
  g.get('native_bid_ask_and_historical_broker_cash_cost_required_for_pilot') is True and
  g.get('cost_stress_scenarios_bps')==[5,10])
 checks['broker_demo_native_feed_protected']=broker.get('broker_data_verified') is True and broker.get('broker')=='Deriv' and broker.get('environment')=='DEMO' and broker.get('account',{}).get('all_positions_protected') is True and fresh(broker,180)
 checks['broker_account_6207_scoped']=audit.get('account_suffix')=='6207' and fresh(audit,480)
 checks['broker_fill_attribution_running']=fresh(fill,300) and type(fill.get('broker_order_requests_sent')) is int and fill['broker_order_requests_sent']>=0
 checks['preserved_risk']=risk.get('risk_budget_pct_per_trade')==.1 and risk.get('portfolio_ceiling_pct')==20 and risk.get('demo_only') is True
 checks['public_deriv_spot_timer_active']=timer_ok('abutron-deriv-public-spot.timer')
 checks['public_deriv_spot_service_success']=service_ok('abutron-deriv-public-spot.service')
 checks['public_deriv_spot_quotes_fresh']=(
  public.get('status')=='DERIV_PUBLIC_SPOT_RESEARCH_FEED_ACTIVE' and fresh(public,900)
  and isinstance(public.get('max_symbol_source_lag_sec'),(int,float))
  and 0<=public['max_symbol_source_lag_sec']<=120)
 checks['public_deriv_official_five_symbol_scope_and_immutable_costs']=(
  public.get('public_api_symbol_identity_verified') is True and
  public.get('historically_correlated_with_authenticated_mt5') is True and
  set(public.get('symbols',{}))==set(('R_10','R_25','R_50','R_75','R_100')) and
  public.get('all_stored_ticks',0)>=30000 and
  public.get('cost_stress_uses_archived_mt5_spread_p95_and_commissions_not_actual_current_spread') is True)
 checks['public_deriv_spot_never_granted_execution_authority']=(
  public.get('broker_order_requests_issued')==0 and
  public.get('models_approved_for_native_mt5_orders')==0 and
  public.get('public_api_quote_is_not_native_mt5_live_ask_or_executable_bid') is True and
  public.get('true_requested_price_to_model_specific_fill_slippage_not_proven') is True)
 checks['tick_intelligence_timer_active']=timer_ok('abutron-tick-intelligence.timer')
 checks['tick_intelligence_job_success']=service_ok('abutron-tick-intelligence.service')
 checks['native_tick_pipeline_source_integrity']=(tick.get('schema')=='abutron.quant.authenticated_tick_microstructure_research.v1'
   and tick.get('instruments')==5 and tick.get('total_native_ticks_deduplicated',0)>=17883
   and tick.get('source_account_full_identity_matched_to_immutable_archive') is True
   and -15<=age(tick,'computed_at_utc')<=1500)
 checks['native_tick_cost_guard_and_no_order_authority']=(tick.get('new_broker_orders')==0
   and tick.get('strategy_promotion_approved_count')==0
   and tick.get('true_order_requested_price_to_fill_slippage_distribution_verified') is False
   and tick.get('export_provenance_is_not_cryptographically_broker_signed') is True)
 checks['native_tick_staleness_not_misrepresented']=(
   (tick.get('native_tick_age_seconds',0)>600 and tick.get('status')=='HISTORICAL_TICK_RESEARCH_ACTIVE_LIVE_NATIVE_CAPTURE_NOT_VERIFIED')
   or (tick.get('native_tick_age_seconds',0)<=600 and tick.get('status')=='RECENT_NATIVE_TICK_EXPORT_RESEARCH_ACTIVE_NO_ORDER_AUTHORITY'))
 with sqlite3.connect('file:'+str(DB)+'?mode=ro',uri=True,timeout=8) as c:
  c.execute('PRAGMA query_only=ON')
  control=c.execute('select desired_enabled,effective_enabled from apex_trade_controls where connection_id=?',(CONNECTION,)).fetchone()
  conn=c.execute('select broker,environment,status from apex_mt5_connections where id=?',(CONNECTION,)).fetchone()
 assert control is not None and conn is not None
 checks['correct_broker_identity']=conn==('Deriv','DEMO','CONNECTED')
 checks['no_unapproved_order_authority']=(g.get('pilot_research_eligible_count',0)>0 or g.get('auto_demo_model_evidence_approved_count',0)>0 or control[1]==0)
 checks['execution_report_model_gate']=e.get('new_native_ledger_records')==0 if g.get('pilot_research_eligible_count',0)==0 else True
 checks['research_report_no_fake_orders']=all(read(WORKBENCH/n).get('models_approved_for_execution',read(WORKBENCH/n).get('models_approved_for_trading',0))==0
  for n in ('walkforward-20261107-v1.json','ridge-walkforward-20261107-v1.json','swing36-walkforward-20261107-v1.json'))
 research=[read(WORKBENCH/n) for n in ('walkforward-20261107-v1.json','ridge-walkforward-20261107-v1.json','swing36-walkforward-20261107-v1.json')]
 claim={'schema':'abutron.quant.research_execution_acceptance.readonly.v1',
  'checked_at_utc':dt.datetime.now(dt.timezone.utc).isoformat(),
  'status':('EVIDENCE_OR_OPERATIONAL_CHECKS_FAILED' if not all(checks.values()) else
            'AUTO_DEMO_MODEL_EVIDENCE_READY' if g.get('auto_demo_model_evidence_approved_count',0)>0 else
            'CONTROLLED_DEMO_PILOT_ELIGIBLE' if g.get('pilot_research_eligible_count',0)>0 else
            'RESEARCH_ACTIVE_FAIL_CLOSED_NO_QUALIFIED_MODELS'),
  'checks_total':len(checks),'checks_passed':sum(checks.values()),
  'checks_failed':[k for k,v in checks.items() if not v],
  'checks':checks,
  'environment':'Deriv DEMO ONLY','account_suffix':'6207',
  'model_count':f.get('model_count'),'forward_journal_total':f.get('journal_total'),
  'forward_matured_total':f.get('matured_total'),
  'current_pilot_models':g.get('pilot_research_eligible_count'),
  'current_auto_models':g.get('auto_demo_model_evidence_approved_count'),
  'model_performance_certified':False,
  'promotion_gate_has_verified_positive_forward_edge':bool(g.get('pilot_research_eligible_count',0)>0 or g.get('auto_demo_model_evidence_approved_count',0)>0),
  'tradingagents_last_review_status':a.get('last_review_status'),
  'native_execution_last_new_ledger_records':e.get('new_native_ledger_records'),
  'current_open_positions':broker.get('account',{}).get('open_positions'),
  'all_open_positions_protected':broker.get('account',{}).get('all_positions_protected'),
  'client_desired_enabled':bool(control[0]),'client_effective_enabled':bool(control[1]),
  'model_attached_verified_broker_fills':fill.get('total_archived_model_broker_fills'),
  'historical_models_tested':sum(len(v.get('symbols',{})) * len(v.get('model_library',[])) if 'model_library' in v
                                 else len(v.get('symbols',{})) for v in research),
  'historical_research_shortlists_total':sum(len(v.get('historical_research_shortlist',[])) for v in research),
  'historical_research_is_not_independent_future_evidence':True,
  'native_tick_quote_count':tick.get('total_native_ticks_deduplicated'),
  'public_deriv_spot_quotes_stored':public.get('all_stored_ticks'),
  'public_deriv_spot_latest_quote_utc':public.get('last_api_quote_utc'),
  'public_deriv_spot_latest_max_lag_seconds':public.get('max_symbol_source_lag_sec'),
  'public_spot_ticker_is_not_mt5_live_executable_bid_ask':True,
  'native_tick_candidate_models_tested':tick.get('model_symbol_candidates'),
  'tick_source_last_quote_utc':tick.get('latest_native_quote_utc'),
  'tick_source_age_seconds':tick.get('native_tick_age_seconds'),
  'tick_live_continuity_verified':tick.get('full_live_tick_continuity_verified'),
  'true_order_request_to_fill_slippage_verified':tick.get('true_order_requested_price_to_fill_slippage_distribution_verified'),
  'no_account_order_or_risk_write_by_this_script':True}
 return claim

def publish(target,report,replace=False):
 if target.is_symlink() or (target.exists() and not replace):raise ValueError('OUTPUT_EXISTS_OR_SYMLINK')
 target.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
 fd,p=tempfile.mkstemp(prefix='.evidence-audit-',dir=target.parent)
 try:
  with os.fdopen(fd,'w') as f:
   json.dump(report,f,sort_keys=True,indent=2,allow_nan=False)
   f.write('\n');f.flush();os.fsync(f.fileno())
  os.chmod(p,0o600);os.replace(p,target)
 finally:
  if os.path.exists(p):os.unlink(p)
def main():
 p=argparse.ArgumentParser()
 p.add_argument('--out',required=True)
 p.add_argument('--replace',action='store_true')
 args=p.parse_args()
 report=inspect()
 publish(Path(args.out),report,args.replace)
 print('QUANT_PRODUCTION_ACCEPTANCE',report['status'],'CHECKS',report['checks_passed'],'/',report['checks_total'],
  'FAILED',report['checks_failed'],'ORDER_WRITES',0,'REPORT',args.out,flush=True)
 if report['checks_failed']:raise SystemExit(2)
if __name__=='__main__':main()
