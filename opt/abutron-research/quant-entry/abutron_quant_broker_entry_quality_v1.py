#!/usr/bin/python3
"""ABUTRON causal no-chasing entry check for the native DEMO dispatcher.

Research provenance: authenticated broker closed-deal retrospective evidence
showed materially negative cash P/L for V10/V50/V100 extended entries.
This is a bounded risk veto, not a proven profitable signal generator.
Only completed M5 signal bars and earlier bars are read; never future prices.
"""
from __future__ import annotations
import math

SCHEMA='abutron.quant.broker_m5_entry_quality.v1'
MAX_EXTENSION_ATR=1.0
BLOCKED_SYMBOLS=frozenset((
    'Volatility 10 Index.0',
    'Volatility 50 Index.0',
    'Volatility 100 Index.0'
))
EMA_ALPHA=2/10
ATR_PERIOD=14
MIN_HISTORY_BARS=61

def evaluate(candles,signal_m5:int,side:str,symbol:str):
    if side not in ('BUY','SELL') or not isinstance(signal_m5,int) or signal_m5%300:
        raise ValueError('INVALID_ENTRY_IDENTITY')
    if symbol not in BLOCKED_SYMBOLS:
        return {'schema':SCHEMA,'eligible':True,'scope':'OUTSIDE_RESEARCH_VETO_SCOPE',
                'symbol':symbol,'signal_m5':signal_m5,'side':side}
    if not isinstance(candles,list) or len(candles)<MIN_HISTORY_BARS:
        raise ValueError('INCOMPLETE_BROKER_M5_ENTRY_HISTORY')
    times=[int(c['time']) for c in candles]
    matches=[i for i,t in enumerate(times) if t==signal_m5]
    if len(matches)!=1 or matches[0]<MIN_HISTORY_BARS-1:
        raise ValueError('SIGNAL_M5_MISSING_OR_UNRELIABLE')
    idx=matches[0]
    # Only the past 61 completed candles ending at the signal bar.
    past=candles[idx-MIN_HISTORY_BARS+1:idx+1]
    row=[]
    for q in past:
        t=int(q['time']);o=float(q['open']);hi=float(q['high'])
        lo=float(q['low']);cl=float(q['close'])
        if t%300 or not all(math.isfinite(v) and v>0 for v in (o,hi,lo,cl)) or lo>min(o,cl) or hi<max(o,cl):
            raise ValueError('BAD_BROKER_M5_QUALITY_INPUT')
        row.append((t,o,hi,lo,cl))
    if any(row[i][0]-row[i-1][0]!=300 for i in range(1,len(row))):
        raise ValueError('NONCONTIGUOUS_BROKER_M5_BARS')
    ema=row[0][4]
    atr=0.
    for i in range(1,len(row)):
        _,o,hi,lo,cl=row[i]
        prior_close=row[i-1][4]
        ema+=EMA_ALPHA*(cl-ema)
        true_range=max(hi-lo,abs(hi-prior_close),abs(lo-prior_close))
        atr=true_range if atr<=0 else (ATR_PERIOD-1)/ATR_PERIOD*atr+true_range/ATR_PERIOD
    if not math.isfinite(atr) or atr<=0:raise ValueError('ZERO_ATR_CANNOT_GUARD_ENTRY')
    signed=(row[-1][4]-ema)/atr * (1 if side=='BUY' else -1)
    return {'schema':SCHEMA,'eligible':signed<=MAX_EXTENSION_ATR,
            'scope':'CAUSAL_M5_SIDE_DIRECTIONAL_EXTENSION',
            'symbol':symbol,'signal_m5':signal_m5,'side':side,
            'side_directed_extension_atr':round(signed,5),
            'max_side_directed_extension_atr':MAX_EXTENSION_ATR}

def selftest():
    bars=[]
    for n in range(75):
        o=100.+.02*n
        bars.append({'time':1800000000+300*n,'open':o,'high':o+.06,
                     'low':o-.06,'close':o+.02})
    t=bars[64]['time']
    valid=evaluate(bars,t,'BUY','Volatility 50 Index.0')
    assert valid['eligible'] is True
    # Altering future candles cannot affect the decision.
    altered=[dict(r) for r in bars]
    altered[70]['open']=100000
    assert evaluate(altered,t,'BUY','Volatility 50 Index.0')==valid
    spike=[dict(r) for r in bars]
    spike[64]['close']=spike[64]['open']+2.
    spike[64]['high']=spike[64]['close']+.05
    chaser=evaluate(spike,t,'BUY','Volatility 50 Index.0')
    assert chaser['eligible'] is False and chaser['side_directed_extension_atr']>1
    assert evaluate(spike,t,'SELL','Volatility 50 Index.0')['eligible'] is True
    assert evaluate(spike,t,'BUY','Volatility 25 Index.0')['eligible'] is True
    try:evaluate(bars[:40],t,'BUY','Volatility 50 Index.0')
    except ValueError:pass
    else:raise AssertionError('ACCEPTED_MISSING_HISTORY')
    print('BROKER_ENTRY_QUALITY_REGRESSION_PASS causal_only future_edit_invariant no_chasing opposite_side_allowed symbol_scoped missing_input_fail_closed no_order_api')

if __name__=='__main__':selftest()
