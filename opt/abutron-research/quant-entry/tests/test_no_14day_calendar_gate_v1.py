#!/usr/bin/env python3
"""ABUTRON 6207: remove 14-day fixed promotion calendar, preserve model/risk evidence.
Research-only synthetic tests: no production account, source, or broker mutation.
"""
import copy,datetime as dt,json,sys,time
from pathlib import Path
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parent),'/opt/abutron-research/quant-entry','/opt/apex-client-mt5/quant-first']
import bounded_promotion_gate_v2 as gate
import abutron_quant_demo_dispatch_v3 as dispatch
import abutron_quant_model_cutover_v3 as cutover
import abutron_prospective_v25_v50_v75_v1 as old_research

def check(name,success):
 if not success:raise AssertionError(name)
 print('NO_14DAY_REGRESSION_PASS',name,flush=True)

def main():
 check('no_14day_threshold_in_active_promotion',not hasattr(gate,'MIN_DAYS'))
 check('no_14day_threshold_in_old_research',not hasattr(old_research,'MIN_DAYS'))
 base=int(dt.datetime(2026,11,7,tzinfo=dt.timezone.utc).timestamp())
 one=[(base+i*2100,105.,100.) for i in range(15)]
 observed=gate.forward_stats(one)
 check('single_day_cannot_estimate_daily_block_variance',
       observed['distinct_utc_days']==1 and
       observed['familywise_dayblock_lower_95_net10_bps'] is None)
 two=one+[(base+86400+i*2100,105.,100.) for i in range(15)]
 observed=gate.forward_stats(two)
 check('two_day_blocks_support_positive_dayblock_estimate',
       observed['distinct_utc_days']==2 and
       observed['familywise_dayblock_lower_95_net5_bps']>0 and
       observed['familywise_dayblock_lower_95_net10_bps']>0)
 metrics=dict(observed,nonoverlapping_observations=30)
 good=gate.decide(metrics,0,True,False)
 check('positive_two_day_metric_can_be_research_pilot_without_14day_wait',
        good[0] is True and good[1] is True and good[2] is False)
 check('sequential_evidence_refuses_weak_12_observation_sample',
       gate.decide(gate.forward_stats(one[:6]+two[15:21]),0,True,False)[0] is False)
 check('invalidated_observations_still_refused',
       gate.decide(metrics,1,True,False)[0] is False)
 check('negative_net_10bps_lower_bound_refused',
       gate.decide(dict(metrics,familywise_dayblock_lower_95_net10_bps=-0.01),0,True,False)[0] is False)
 check('bad_risk_policy_refuses_promotion',gate.decide(metrics,0,False,False)[1] is False)
 roots=Path('/var/lib/abutron-quant-first/rdagent-qwen-discovery')
 g=json.loads((roots/'promotion-latest.json').read_text())
 g.update({'fixed_200_sample_wait_removed':True,
   'sequential_stopping_method':'BOUNDED_UTILITY_MIXTURE_SUPERMARTINGALE_V1',
   'native_bid_ask_and_historical_broker_cash_cost_required_for_pilot':True})

 b=json.loads((roots/'native-bridge-latest.json').read_text())
 f=json.loads((roots/'forward-latest.json').read_text())
 target='Volatility 25 Index.0|momentum_36'
 m=g['models'][target]
 m.update({'nonoverlapping_observations':30,'distinct_utc_days':2,
  'one_sided_familywise_evalue_log':metrics['one_sided_familywise_evalue_log'],
  'one_sided_familywise_bounded_utility_pass':True,
  'public_shadow_sequential_evidence_pass':True,
  'native_bid_ask_cost_shadow_statistical_pass':True,
  'invalidated_samples':0,'familywise_dayblock_lower_95_net5_bps':4.,
  'familywise_dayblock_lower_95_net10_bps':1.,
  'prospective_positive_edge_verified':True,'pilot_research_eligible':True,
  'model_auto_demo_evidence_approved':False})
 paths={dispatch.GATE:g,dispatch.BRIDGE:b,cutover.FORWARD:f}
 def fixture(p,expected,age):
  return copy.deepcopy(paths[p])
 with patch.object(cutover,'fresh',side_effect=fixture):
  _,_,approved=dispatch.trusted_gate(time.time())
  check('native_dispatcher_accepts_two_day_positive_evidence',target in approved)
  m['distinct_utc_days']=1
  try: dispatch.trusted_gate(time.time())
  except dispatch.Denied:
   check('dispatcher_requires_calculable_dayblock_evidence',True)
  else: raise AssertionError('dispatcher trusted one-day forged statistic')
  m['distinct_utc_days']=2
  m['familywise_dayblock_lower_95_net10_bps']=-.1
  try: dispatch.trusted_gate(time.time())
  except dispatch.Denied:
   check('dispatcher_refuses_negative_cost_adjusted_edge',True)
  else: raise AssertionError('dispatcher accepted negative edge')
 print('ALL_NO_14DAY_CALENDAR_REGRESSIONS_PASS',12,'NO_BROKER_ORDERS')
if __name__=='__main__':main()
