#!/usr/bin/env python3
"""Offline integration tests: 3 DEMO owner brains, native M5, no broker."""
import os,sqlite3,json,hashlib,math,importlib.util,sys
from pathlib import Path
from types import SimpleNamespace
import numpy as np
from abutron.brain.unified import load_unified
from abutron.brain.signals import build_signal_bundle
from abutron.agent.interfaces import AgentContext,Direction
from abutron.agent.substrate import BrainSubstrate
from abutron.agent.reasoning import RuleReasoningBackend
ROOT=Path('/var/lib/abutron-v9-eight-account-learning/active-owner-models')
V50='Volatility 50 Index.0'
os.environ.update(ABUTRON_DERIV_PROJECT_MARKET='1',ABUTRON_LIVE_TRADING_ENABLED='false')
def model_path(a):
 with sqlite3.connect('file:/var/lib/abutron-v9-production-'+a+'/engine.db?mode=ro',uri=True) as con:
  owner=con.execute('select owner_id from candidates order by created_at desc limit 1').fetchone()[0]
 d=ROOT/hashlib.sha256(owner.encode()).hexdigest()/'latest.json'
 info=json.loads(d.read_bytes());return Path(info['model_path'])
def bundle_from(account,symbol):
 data=json.loads(Path('/var/lib/abutron-v9-production-'+account+'/deriv-native-market.json').read_bytes())
 specs=data['instruments'][symbol]
 bars=[dict(open=float(x[1]),high=float(x[2]),low=float(x[3]),close=float(x[4]),
        volume=float(x[5]),point=float(specs['point']),open_time=str(x[0]))
       for x in specs['bars']]
 bundle=build_signal_bundle(bars,symbol=symbol)
 return bundle,specs
stats={}
for account in ('6207','7593','9244'):
 brain=load_unified(str(model_path(account).parent),mc_samples=1)
 assert brain is not None
 metrics={'identity_masked':0,'negative_ema_trend_observations':0,
         'legacy_buy_in_bearish':0,'repaired_buy_in_bearish':0,
         'repaired_sell':0,'repaired_hold':0,'repaired_buy':0,
         'v25_unchanged':0,'v100_unchanged':0,'flag_off_preserved':0}
 for sym in (V50,'Volatility 25 Index.0','Volatility 100 Index.0'):
  bundle,spec=bundle_from(account,sym)
  for i in range(len(bundle.closes)-42,len(bundle.closes)):
   kw=dict(symbol=sym,closes=bundle.closes[:i+1],
     highs=bundle.highs[:i+1],lows=bundle.lows[:i+1],
     regime=bundle.regimes[i],market_features=bundle.market_features[i])
   os.environ['ABUTRON_V50_DEMO_ENTRY_REPAIR']='0'
   old=brain.decide(**kw)
   os.environ['ABUTRON_V50_DEMO_ENTRY_REPAIR']='1'
   new=brain.decide(**kw)
   assert len(new.features)==49 and len(old.features)==49
   if sym==V50:
    idx=23+brain.symbol_ids.index(V50)
    assert old.features[idx]==1 and new.features[idx]==0
    metrics['identity_masked']+=1
    bearish=bool(kw['market_features'][6]<0 and kw['market_features'][19]<0)
    metrics['negative_ema_trend_observations']+=int(bearish)
    metrics['legacy_buy_in_bearish']+=int(old.direction=='BUY' and bearish)
    metrics['repaired_buy_in_bearish']+=int(new.direction=='BUY' and bearish)
    metrics['repaired_sell']+=int(new.direction=='SELL')
    metrics['repaired_hold']+=int(new.direction=='HOLD')
    metrics['repaired_buy']+=int(new.direction=='BUY')
    assert not (bearish and new.direction=='BUY'),(account,i,bearish,new.direction)
   else:
    assert new.direction==old.direction
    assert new.features==old.features
    assert abs(new.conviction-old.conviction)<1e-10
    if sym=='Volatility 25 Index.0':metrics['v25_unchanged']+=1
    else:metrics['v100_unchanged']+=1
   os.environ['ABUTRON_V50_DEMO_ENTRY_REPAIR']='0'
   replay=brain.decide(**kw)
   assert replay.direction==old.direction and replay.features==old.features
   metrics['flag_off_preserved']+=1
 # Test signal provenance using one exact native feature/context.
 b,spec=bundle_from(account,V50)
 ctx=AgentContext(symbol=V50,bar_open=0,bar_close=b.closes[-1], high=b.highs[-1],low=b.lows[-1],
  closes=b.closes,highs=b.highs,lows=b.lows,
  extras={'native_causal_market_features':b.market_features[-1],
  'native_causal_market_regime':b.regimes[-1],
  'native_causal_signal_version':'signals_v2_causal_proxy_v1'})
 os.environ['ABUTRON_V50_DEMO_ENTRY_REPAIR']='1'
 sig=BrainSubstrate(brain=brain).predict(ctx)
 assert sig.brain_source=='nexus_unified_v50_demo_entry_debias49',sig
 assert len(sig.features)==49 and sig.features[23+brain.symbol_ids.index(V50)]==0
 assert sig.direction in (Direction.HOLD,Direction.BUY,Direction.SELL)
 stats[account]=metrics
print('NATIVE_M5_3_OWNER_SCOPED_REPAIR',json.dumps(stats,sort_keys=True))

# Online training/inference feature parity, only V50 DEMO gets the zero mask.
path='/tmp/abutron-v50-demo-entry-repair-20261122-v2/train_from_trades_causal.py'
spec=importlib.util.spec_from_file_location('v50_online_training_isolated_test',path)
module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module
spec.loader.exec_module(module)
class MockBrain:
 def __init__(self):
  self.symbol_ids=brain.symbol_ids
  self.ensemble=SimpleNamespace(members=[SimpleNamespace(
   model=SimpleNamespace(sizes=[49,48]))])
  self.loss_guard=SimpleNamespace(stats=lambda:{})
  self.trained_inputs=[];self.learn_inputs=[]
 def unified_features_from_market(self,m,sym):
  return list(m)+[float(x==sym) for x in self.symbol_ids]
 def online_learn_features(self,features,returns,*,symbol):
  self.trained_inputs.append((symbol,list(features),returns));return {'updated':True}
 def learn_from_trade(self,**kwargs):self.learn_inputs.append(kwargs)
class MockAlign:
 def signal_window(self,sym,t):
  return dict(market_features=[0.1]*23,regime='high_vol')
fake=MockBrain()
trade=lambda sym:SimpleNamespace(symbol=sym,entry_time=123.0,
 entry_price=10.,exit_price=9.,direction='BUY',pnl=-12.5,
 entry_type='CONFIRM',entry_quality=0.5)
for flagged in (False,True):
 f=MockBrain()
 done,skipped,_=module.train_online(f,[trade(V50),trade('Volatility 25 Index.0')],
                                MockAlign(),v50_demo_debias=flagged)
 assert done==2 and skipped==0
 vslot=23+f.symbol_ids.index(V50)
 pslot=23+f.symbol_ids.index('Volatility 25 Index.0')
 assert f.trained_inputs[0][1][vslot]==(0. if flagged else 1.)
 assert f.learn_inputs[0]['features'][vslot]==(0. if flagged else 1.)
 assert f.trained_inputs[1][1][pslot]==1.0
 assert len(f.trained_inputs[0][1])==49 and len(f.trained_inputs[1][1])==49
print('TRAINER_PARITY_PASS','default_unchanged=True','v50_debiased_with_flag=True',
      'V25_unchanged=True','49_dimensions=True','broker_orders=0')
