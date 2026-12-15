#!/usr/bin/env python3
"""Isolated ABUTRON quantum-to-TradingAgents-to-native DEMO protocol smoke test.
Everything written here lives in TemporaryDirectory. Never references a real
MT5 terminal, broker account, live approval or production SQLite for writing.
"""
import datetime as dt, hashlib, json, pathlib, sqlite3, sys, tempfile, time
from contextlib import ExitStack
from unittest.mock import patch
sys.path[:0]=['/opt/abutron-research/quant-entry','/opt/apex-client-mt5']
import abutron_quant_demo_dispatch_v3 as d
import customer_order_ledger as led
import abutron_quant_tradingagents_link_v1 as advisory

SYM='Volatility 25 Index.0'
FACTOR='TEST_ONLY_FROZEN_FACTOR'
VERSION='a'*64
COHORT='b'*64
OWNER='c'*32
CID='d'*32
LOGIN='<num>'
SERVER='Deriv-Demo'
pass_count=0

def pass_test(name):
 global pass_count
 pass_count+=1
 print('ISOLATED_SMOKE_PASS',name,flush=True)

class Fixture:
 def __init__(self,base,conflict=False):
  self.root=base
  self.db=base/'prospective.sqlite3'
  self.ledger=base/'execution-ledger.sqlite3'
  self.customer=base/'accounts.sqlite3'
  self.market=base/'native-market.json'
  self.provenance=base/'provenance'
  self.report=base/'dispatch.json'
  self.files=base/'FAKE-TERMINAL'/'MQL5'/'Files'
  self.folder=self.files/'ABUTRON'
  self.folder.mkdir(parents=True)
  (self.folder/'receipts').mkdir()
  (self.folder/'execution-audit').mkdir()
  self.entry=(int(time.time())//300)*300
  self.now=float(self.entry)+2.4
  self.signal=self.entry-600
  self.first=dt.datetime.fromtimestamp(self.signal+360,dt.timezone.utc).isoformat()
  self.candle={'time':self.signal,'open':100.0,'high':101.0,'low':99.0,'close':100.5}
  self.digest=hashlib.sha256(json.dumps(self.candle,sort_keys=True).encode()).hexdigest()
  self.market.write_text(json.dumps({
    'source':'Deriv DEMO MT5','execution_enabled':False,
    'generated_at_utc':dt.datetime.fromtimestamp(self.now,dt.timezone.utc).isoformat(),
    'data':{SYM:{'M5':[self.candle]}}}))
  with sqlite3.connect(self.db) as c:
   c.execute("""create table signals(symbol text,factor text,model_version text,
      signal_m5 integer,first_observed_utc text,future_entry_m5 integer,
      side text,signal_bar_sha text,status text)""")
   c.execute("insert into signals values(?,?,?,?,?,?,?,?,?)",
    (SYM,FACTOR,VERSION,self.signal,self.first,self.entry,'BUY',self.digest,'WAITING'))
   if conflict:
    c.execute("insert into signals values(?,?,?,?,?,?,?,?,?)",
     (SYM,FACTOR+'-conflict',VERSION,self.signal,self.first,self.entry,'SELL',self.digest,'WAITING'))
  with sqlite3.connect(self.customer) as c:
   c.executescript("""create table apex_mt5_connections
     (id text primary key,broker text,environment text,status text);
    create table apex_trade_controls
     (connection_id text primary key,desired_enabled integer,effective_enabled integer);""")
   c.execute("insert into apex_mt5_connections values(?,?,?,?)",(CID,'Deriv','DEMO','CONNECTED'))
   c.execute("insert into apex_trade_controls values(?,?,?)",(CID,1,1))
  self.original_new=led.new
  self.original_new(self.ledger).close()
  self.ea={'protocol_version':3,'native_demo_orders_enabled':True,
    'terminal_trade_allowed':True,'account_trade_allowed':True,
    'pending_orders':0,'files':self.files,'nonce':'SIMULATED_NONCE_001'}
  self.row=(CID,OWNER,'Deriv','DEMO',SERVER,'CONNECTED',
    'TEST_WORKER',LOGIN,1,1,'synthetic')
  self.account={'equity_usd':10000.0}
  self.approved={SYM+'|'+FACTOR:
    {'model_version':VERSION,'stage':'CONTROLLED_DEMO_PILOT','cohort_sha256':COHORT}}
  if conflict:
   self.approved[SYM+'|'+FACTOR+'-conflict']=dict(self.approved[SYM+'|'+FACTOR])
 def approvals(self,now):
  return {},{},self.approved
 def create_native_markers(self):
  now=int(time.time())
  nonce=self.ea['nonce']
  (self.files/('ABUTRON_EXECUTION_AUDIT_V1_'+nonce+'.txt')).write_text(
    '\n'.join(['ABUTRON_EXECUTION_AUDIT_READY_V1',nonce,LOGIN,SERVER,
       str(now),'research-auditor','1','1'])+'\n')
  (self.files/('ABUTRON_OPTIONC_DERIV_CAPABILITY_V2_'+nonce+'.txt')).write_text(
    '\n'.join(['APEX_OPTIONC_ADAPTIVE_CAPABILITY_V2',nonce,LOGIN,SERVER,'DERIV',
      str(now),'1','0.10','20'])+'\n')
  import os
  os.utime(self.files/('ABUTRON_OPTIONC_DERIV_CAPABILITY_V2_'+nonce+'.txt'),(now,now))
 def context(self):
  es=ExitStack()
  es.enter_context(patch.object(d,'DB',self.db))
  es.enter_context(patch.object(d,'LEDGER',self.ledger))
  es.enter_context(patch.object(d,'MARKET',self.market))
  es.enter_context(patch.object(d,'PROVENANCE',self.provenance))
  es.enter_context(patch.object(d,'REPORT',self.report))
  es.enter_context(patch.object(d,'CID',CID))
  es.enter_context(patch.object(d.cutover,'DB',self.customer))
  es.enter_context(patch.object(d.cutover,'account',lambda:(self.row,self.ea,self.account,set())))
  es.enter_context(patch.object(d,'check_owner',lambda:{'demo_only':True}))
  es.enter_context(patch.object(d,'trusted_gate',self.approvals))
  es.enter_context(patch.object(led,'new',lambda:self.original_new(self.ledger)))
  # The isolated test clock is fixed to the 5-minute entry boundary.
  es.enter_context(patch.object(time,'time',lambda:self.now))
  original_datetime=dt.datetime
  fake=self.now
  class FrozenDateTime(original_datetime):
   @classmethod
   def now(cls,tz=None):
    return original_datetime.fromtimestamp(fake,tz or dt.timezone.utc)
  es.enter_context(patch.object(led.datetime,'datetime',FrozenDateTime))
  self.create_native_markers()
  return es
 def ledger_rows(self):
  with sqlite3.connect(self.ledger) as c:
   return c.execute('select signal_key,state,buffered_loss_usd from attempts').fetchall()
 def native_request(self):
  return self.folder/d.native.REQUEST_NAME

def run_success(base):
 f=Fixture(base)
 # Assert real native EA readiness enforcement, against fake local marker files.
 try:
  d.check_native(f.row,f.ea,f.account,set(),time.time())
  raise AssertionError('missing audit marker must prevent any order')
 except (d.Denied,d.native.Refused):
  pass_test('missing_native_audit_refused')
 f.create_native_markers()
 assert d.check_native(f.row,f.ea,f.account,set(),time.time())==f.folder
 pass_test('native_ea_audit_risk_capacity_verified_in_fake_terminal')
 with f.context():
  due=d.due_models(f.now,f.approved,json.loads(f.market.read_text()))
  assert len(due)==1 and due[0]['side']=='BUY'
  pass_test('prospective_frozen_broker_bar_eligible_in_entry_window')
  # The real ledger reserve, unknown transition, native client audit and
  # native atomic request methods are all used; only paths/account are faked.
  count=d.attempt_once(f.now,f.approved)
  assert count==1
  rows=f.ledger_rows()
  assert len(rows)==1 and rows[0][1]=='SUBMISSION_UNKNOWN'
  assert abs(rows[0][2]-10.0)<.0001
  native=f.native_request()
  assert native.is_file() and str(native.resolve()).startswith(str(base.resolve()))
  request=native.read_text()
  assert request.startswith('APEX_NATIVE_ADAPTIVE_ORDER_V3\n')
  assert 'SEND_DEMO_ONLY' in request and '\n0.10\n' in request
  assert '\nBUY\n' in request
  ctx=f.folder/'execution-audit'/(rows[0][0]+'.client.txt')
  assert ctx.is_file()
  prov=json.loads((f.provenance/(rows[0][0]+'.json')).read_text())
  assert prov['model_version']==VERSION and prov['model_stage']=='CONTROLLED_DEMO_PILOT'
  assert prov['tradingagents_can_authorize_or_veto_execution'] is False
  assert prov['broker']=='Deriv' and prov['environment']=='DEMO'
  assert prov['orders_acknowledged']==0
  pass_test('single_demo_native_request_ledger_unknown_before_send_and_provenance')
  original=request
  try:
   d.attempt_once(f.now,f.approved)
   raise AssertionError('replay must fail')
  except d.Denied:
   pass
  assert len(f.ledger_rows())==1 and native.read_text()==original
  pass_test('duplicate_replay_refused_without_broker_write')

def run_revoked_switch(base):
 f=Fixture(base)
 f.create_native_markers()
 with f.context():
  # Switch OFF at the critical after-reservation instant, before native order IO.
  original_reserve=d.ledger.reserve
  def reserve_then_turn_off(*args,**kwargs):
   result=original_reserve(*args,**kwargs)
   with sqlite3.connect(f.customer) as c:
    c.execute('update apex_trade_controls set desired_enabled=0,effective_enabled=0')
   return result
  with patch.object(d.ledger,'reserve',side_effect=reserve_then_turn_off):
   try:
    d.attempt_once(f.now,f.approved)
    raise AssertionError('order must be denied after customer OFF')
   except d.Denied as e:
    assert 'CUSTOMER_SWITCH_REVOKED' in str(e),str(e)
  assert f.ledger_rows()[0][1]=='SUBMISSION_UNKNOWN'
  assert not f.native_request().exists()
  pass_test('client_off_after_durable_reservation_prevents_native_request')

def run_revoked_promotion(base):
 f=Fixture(base)
 f.create_native_markers()
 with f.context():
  # attempt_once receives an earlier approved snapshot. Recheck fails here.
  with patch.object(d,'trusted_gate',return_value=({},{},{})):
   try:
    d.attempt_once(f.now,f.approved)
    raise AssertionError('revoked promotion must prevent native request')
   except d.Denied as e:
    assert 'MODEL_GATE_REVOKED' in str(e),str(e)
  assert len(f.ledger_rows())==1 and f.ledger_rows()[0][1]=='SUBMISSION_UNKNOWN'
  assert not f.native_request().exists()
  pass_test('model_promotion_revoked_after_reservation_prevents_native_request')

def run_expired_and_tampered(base):
 f=Fixture(base)
 market=json.loads(f.market.read_text())
 with f.context():
  assert d.due_models(f.now+12,f.approved,market)==[]
  pass_test('stale_entry_window_refused')
  market['data'][SYM]['M5'][0]['close']+=.1
  try:
   d.due_models(f.now,f.approved,market)
   raise AssertionError('tampered candle must never pass')
  except d.Denied as e:
   assert 'HASH_NOT_BROKER_ATTESTED' in str(e),str(e)
  pass_test('tampered_broker_candle_hash_refused')
  assert d.due_models(f.now,{},market)==[]
  pass_test('no_approved_quant_model_refuses_execution')

def run_conflicting(base):
 f=Fixture(base,conflict=True)
 with f.context():
  assert d.due_models(f.now,f.approved,json.loads(f.market.read_text()))==[]
  pass_test('conflicting_buy_sell_models_for_same_bar_refused')

def main():
 with tempfile.TemporaryDirectory(prefix='ABUTRON_DEMO_NO_BROKER_IO_') as tmp:
  root=pathlib.Path(tmp)
  for name,fn in [('success',run_success),('off',run_revoked_switch),
                  ('promotion',run_revoked_promotion),
                  ('bad_signal',run_expired_and_tampered),
                  ('conflict',run_conflicting)]:
   p=root/name;p.mkdir()
   fn(p)
  print('ISOLATED_DEMO_E2E_PROTOCOL_PASS',pass_count,
    'NO_PRODUCTION_FILES_MODIFIED', 'NO_LIVE_BROKER_REQUEST',
    'NO_REAL_BROKER_FILLS_CLAIMED',flush=True)
if __name__=='__main__':main()
