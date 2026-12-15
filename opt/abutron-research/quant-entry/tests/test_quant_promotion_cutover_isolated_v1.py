#!/usr/bin/env python3
"""ABUTRON 6207 synthetic promotion -> client switch -> ledger authorization tests.
All state/database/report writes are in TemporaryDirectory; no MT5 access.
"""
import copy,json,pathlib,sqlite3,sys,tempfile,time
from unittest.mock import patch
sys.path[:0]=[str(pathlib.Path(__file__).resolve().parent),'/opt/abutron-research/quant-entry']
import abutron_quant_model_cutover_v3 as cut
import abutron_quant_demo_dispatch_v3 as disp

def test_gate_contract():
 root=pathlib.Path('/var/lib/abutron-quant-first/rdagent-qwen-discovery')
 genuine={n:json.loads((root/n).read_text()) for n in
 ('promotion-latest.json','native-bridge-latest.json','forward-latest.json')}
 g=copy.deepcopy(genuine['promotion-latest.json'])
 g.update({'fixed_200_sample_wait_removed':True,
  'sequential_stopping_method':'BOUNDED_UTILITY_MIXTURE_SUPERMARTINGALE_V1',
  'native_bid_ask_and_historical_broker_cash_cost_required_for_pilot':True})

 b=copy.deepcopy(genuine['native-bridge-latest.json'])
 f=copy.deepcopy(genuine['forward-latest.json'])
 symbol='Volatility 25 Index.0|momentum_36'
 assert symbol in g['models']
 item=g['models'][symbol]
 item.update({'nonoverlapping_observations':30,'distinct_utc_days':2,
  'one_sided_familywise_evalue_log':12.<num>,
  'one_sided_familywise_bounded_utility_pass':True,
  'public_shadow_sequential_evidence_pass':True,
  'native_bid_ask_cost_shadow_statistical_pass':True,
  'invalidated_samples':0,'familywise_dayblock_lower_95_net5_bps':2.1,
  'familywise_dayblock_lower_95_net10_bps':1.1,
  'prospective_positive_edge_verified':True,
  'pilot_research_eligible':True,
  'model_auto_demo_evidence_approved':False})
 g['pilot_research_eligible_count']=1
 def fresh(path,schema,age):
  return copy.deepcopy({disp.GATE:g,disp.BRIDGE:b,cut.FORWARD:f}[path])
 with patch.object(cut,'fresh',side_effect=fresh):
  got_g,got_b,approved=disp.trusted_gate(time.time())
  assert approved[symbol]['model_version']==item['model_version']
  assert approved[symbol]['stage']=='CONTROLLED_DEMO_PILOT'
  print('ISOLATED_GATE_PASS_frozen_cohort_one_positively_validated_pilot')
  item['familywise_dayblock_lower_95_net10_bps']=-.01
  try:disp.trusted_gate(time.time());raise AssertionError('negative edge approved')
  except disp.Denied:print('ISOLATED_GATE_PASS_negative_confidence_bound_refused')
  item['familywise_dayblock_lower_95_net10_bps']=1.1
  item['invalidated_samples']=1
  try:disp.trusted_gate(time.time());raise AssertionError('invalid samples approved')
  except disp.Denied:print('ISOLATED_GATE_PASS_invalidated_evidence_refused')
  item['invalidated_samples']=0
  b['source_cohort_hashes']={}
  try:disp.trusted_gate(time.time());raise AssertionError('cohort mismatch approved')
  except disp.Denied:print('ISOLATED_GATE_PASS_changed_cohort_hash_refused')

def test_cutover_db():
 with tempfile.TemporaryDirectory(prefix='ABUTRON_FAKE_CUTOVER_NO_BROKER_IO_') as path:
  base=pathlib.Path(path)
  db=base/'customer.sqlite3'
  report=base/'cutover.json'
  with sqlite3.connect(db) as c:
   c.executescript("""CREATE TABLE apex_mt5_connections(
     id text primary key,account_id text,broker text,environment text,
     broker_server text,status text);
    CREATE TABLE apex_trade_controls(connection_id text primary key,
     desired_enabled integer,effective_enabled integer,updated_at integer,
     last_error text);
    CREATE TABLE apex_trade_control_audit(account_id text,connection_id text,
     requested_enabled integer,outcome text,occurred_at integer);""")
   c.execute('insert into apex_mt5_connections values(?,?,?,?,?,?)',
     (cut.CID,'a'*32,'Deriv','DEMO','Deriv-Demo','CONNECTED'))
   c.execute('insert into apex_trade_controls values(?,1,0,0,?)',(cut.CID,None))
  row=(cut.CID,'a'*32,'Deriv','DEMO','Deriv-Demo','CONNECTED',
    'SIMULATED-WORKER','SIMULATED6207',1,0,'timestamp')
  ac=(row,{'protocol_version':3},{'equity_usd':10000},set())
  models={'pilot_research_eligible_count':1,'auto_demo_model_evidence_approved_count':0}
  forward={'model_count':35}
  def eligible():return models,{},forward
  def get():
   with sqlite3.connect(db) as c:
    return c.execute('select desired_enabled,effective_enabled from apex_trade_controls').fetchone()
  with patch.object(cut,'DB',db),patch.object(cut,'ROOT',base),patch.object(cut,'REPORT',report),patch.object(cut,'operator',return_value={'demo_only':True}),patch.object(cut,'account',return_value=ac):
   with patch.object(cut,'eligible_model',side_effect=eligible):
    assert cut.acknowledge() is True and get()==(1,1)
    assert cut.delegation_active(cut.CID,'a'*32,1) is True
    print('ISOLATED_SWITCH_PASS_positive_quant_model_grants_demo_effective_on')
   with patch.object(cut,'eligible_model',side_effect=cut.Denied('NO_INDEPENDENT_POSITIVE_EDGE_MODELS')):
    assert cut.acknowledge() is False and get()==(1,0)
    assert cut.delegation_active(cut.CID,'a'*32,1) is False
    print('ISOLATED_SWITCH_PASS_revoke_model_removes_effective_authority')
   with patch.object(cut,'eligible_model',side_effect=eligible):
    with sqlite3.connect(db) as c:
     c.execute('update apex_trade_controls set desired_enabled=0')
    assert cut.acknowledge() is False and get()==(0,0)
    print('ISOLATED_SWITCH_PASS_customer_off_dominates_promoted_model')
   with sqlite3.connect(db) as c:
    n=c.execute('select count(*) from apex_trade_control_audit').fetchone()[0]
    print('ISOLATED_CUTOVER_AUDIT_ROWS',n)
 print('ISOLATED_PROMOTION_CUTOVER_TOTAL_PASS',7,
       'NO_PRODUCTION_DB_IO','NO_BROKER_IO')

if __name__=='__main__':
 test_gate_contract()
 test_cutover_db()
