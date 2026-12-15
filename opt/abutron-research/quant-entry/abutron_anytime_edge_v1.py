#!/usr/bin/python3
"""Fixed-hypothesis, sequential bounded-utility evidence for 35 frozen models.

Research pilot screening only, not profit certification or actual broker-fill proof.
Assumes frozen prospective nonoverlapping outcomes with conditional mean bounded
utility under H0 <= 0. Repeated checks use a nonnegative e-process (mixture
of Hoeffding supermartingales) with model-family Bonferroni correction.

E-value rejects bounded-utility H0, not directly the unbounded arithmetic
profit null. Both measured net-after-cost mean and day-block lower bound
are separately required downstream.
"""
from __future__ import annotations
import math
from datetime import datetime,timezone

SCHEMA='abutron.anytime.bounded_utility_evalue.v1'
METHOD='BOUNDED_UTILITY_MIXTURE_SUPERMARTINGALE_V1'
FAMILYWISE_ALPHA=0.05
FROZEN_MODELS=35
UTILITY_SCALE_BPS=45.
LAMBDAS=(0.125,0.25,0.5,1.0)
MIN_DISTINCT_UTC_DAYS=2
LOG_E_THRESHOLD=math.log(FROZEN_MODELS/FAMILYWISE_ALPHA)

def evaluate(net10_bps):
    vals=list(net10_bps)
    if any(not isinstance(x,(float,int)) or isinstance(x,bool)
           or not math.isfinite(x) for x in vals):
        raise ValueError('NONFINITE_OR_UNTRUSTED_FORWARD_NET_RETURN')
    if len(vals)>100000:
        raise ValueError('EXCESSIVE_FORWARD_EVIDENCE')
    score=sum(math.tanh(x/UTILITY_SCALE_BPS) for x in vals)
    # For Y in [-1,1] with E[Y|history]<=0 under the calibrated null,
    # exp(lambda*sum(Y) - n*lambda^2/2) is a nonnegative supermartingale.
    logs=[lam*score-0.5*len(vals)*lam*lam for lam in LAMBDAS]
    peak=max(logs)
    logmix=peak+math.log(sum(math.exp(t-peak) for t in logs)/len(logs))
    pass_evalue=logmix>=LOG_E_THRESHOLD
    return {'sequential_method':METHOD,
       'sequential_independent_events':len(vals),
       'bounded_utility_sum':round(score,8),
       'one_sided_familywise_evalue_log':round(logmix,8),
       'one_sided_familywise_boundary_log':round(LOG_E_THRESHOLD,8),
       'one_sided_familywise_bounded_utility_pass':pass_evalue}

def precommit():
    return {'schema':SCHEMA,'method':METHOD,
        'familywise_error_budget':FAMILYWISE_ALPHA,
        'frozen_model_count':FROZEN_MODELS,
        'bounded_utility_transform':'tanh(cost_adjusted_net10_bps/45)',
        'utility_scale_bps':UTILITY_SCALE_BPS,
        'betting_lambdas':list(LAMBDAS),
        'evalue_familywise_boundary_log':round(LOG_E_THRESHOLD,8),
        'min_distinct_utc_days':MIN_DISTINCT_UTC_DAYS,
        'fixed_200_observation_requirement':False,
        'metric_hypothesis':'NONPOSITIVE_CONDITIONAL_BOUNDED_UTILITY',
        'does_not_certify_unbounded_arithmetic_expectancy':True,
        'does_not_authorize_broker_orders':True,
        'source_is_new_frozen_forward_events_only':True}

def self_test():
    a=evaluate([])
    assert a['one_sided_familywise_evalue_log']==0 and not a['one_sided_familywise_bounded_utility_pass']
    assert not evaluate([-20.]*300)['one_sided_familywise_bounded_utility_pass']
    assert not evaluate([0.]*1000)['one_sided_familywise_bounded_utility_pass']
    assert not evaluate([100.]*12)['one_sided_familywise_bounded_utility_pass']
    good=evaluate([100.]*30)
    assert good['one_sided_familywise_bounded_utility_pass'] and good['sequential_independent_events']<200
    assert evaluate([100.]*30+[-100.]*40)['one_sided_familywise_bounded_utility_pass'] is False
    try:evaluate([float('nan')])
    except ValueError:pass
    else:raise AssertionError('NAN_ACCEPTED')
    print('ANYTIME_EVALUE_TEST_PASS no_data lose zero 12_not_enough 30_extreme_can_pass loss_reversal invalid_nan no_200_floor')

if __name__=='__main__':self_test()
