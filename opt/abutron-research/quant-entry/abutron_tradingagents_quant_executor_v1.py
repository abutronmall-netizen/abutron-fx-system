#!/usr/bin/env python3
"""TradingAgents-driven execution ORCHESTRATOR for ABUTRON Deriv DEMO 6207.
Qwen analysis runs asynchronously in TradingAgentsGraph; its opinions are
linked to model version/market bar in the native ledger provenance.
Only the independent quant promotion gate and risk/account/MT5 modules decide
whether any order is dispatched. Execution is through the ONE existing
durable native V3 writer; no second trading authority is created.
"""
from __future__ import annotations
import argparse,datetime as dt,json,sqlite3,sys,time
from pathlib import Path
sys.path.insert(0,'/opt/abutron-research/quant-entry')
import abutron_quant_demo_dispatch_v3 as native
import abutron_quant_tradingagents_link_v1 as link

ROOT=Path('/var/lib/abutron-quant-first/rdagent-qwen-discovery')
TA=Path('/var/lib/abutron-tradingagents-quant-advisory/latest.json')
OUT=ROOT/'tradingagents-quant-executor-latest.json'
def utc():return dt.datetime.now(dt.timezone.utc).isoformat()
def advice_status():
 try:
  x=native.read(TA,30000)
  if (x.get('schema')!='abutron.tradingagents.quant_advisory_scheduler.v1'
      or x.get('trading_authority') is not False
      or x.get('no_direct_broker_orders') is not True):
   return {'state':'ADVISORY_PROOF_INVALID'}
  return {'state':'ASYNCHRONOUS_RESEARCH_ACTIVE',
    'latest_advice_utc':x.get('checked_at_utc'),
    'last_review_status':x.get('last_review_status'),
    'latest_review_symbol':x.get('last_review_symbol'),
    'model':x.get('model')}
 except (OSError,ValueError,KeyError,TypeError):
  return {'state':'ADVISORY_NOT_AVAILABLE'}
def read_ledger():
 with sqlite3.connect('file:'+str(native.LEDGER)+'?mode=ro',uri=True,timeout=4) as c:
  c.execute('pragma query_only=on')
  return c.execute("""SELECT COUNT(*) FROM attempts WHERE connection_id=?""",
     (native.CID,)).fetchone()[0]
def emit(doc):
 native.atomic(OUT,doc)
 print('TRADINGAGENTS_QUANT_EXECUTION_COORDINATOR',doc['status'],
  'new_native_order_ledger_records',doc.get('new_native_ledger_records',0),
  'auto_authorization_by_tradingagents',False,
  'broker_fills_claimed',0,flush=True)
def run(mode):
 now=time.time()
 if mode=='inspect':
  native.run('inspect')
  try:
   g,b,approved=native.trusted_gate(now)
   status={'status':'INSPECTION_ONLY','promoted_quant_models':len(approved)}
  except Exception as e:
   status={'status':'INSPECTION_BLOCKED','reason':str(e)[:160]}
  print('TRADINGAGENTS_EXECUTOR_INSPECT',json.dumps(
   {**status,'advisory':advice_status(),
   'additional_order_authority':False,'orders_sent':0},sort_keys=True))
  return
 # The existing quant dispatcher owns its own native single-writer lock,
 # customer controls, exact broker session, daily order cap and risk budget.
 # Do not interpose a slow LLM inference within the 11.5 second M5 window.
 before=read_ledger()
 doc={'schema':'abutron.tradingagents.quant_execution_orchestration.v1',
  'checked_at_utc':utc(),'account_suffix':'6207',
  'broker':'Deriv','environment':'DEMO',
  'status':'NATIVE_QUANT_DISPATCH_INVOCATION_STARTED',
  'advisory_analysis':advice_status(),
  'quant_promotion_controls_enforced_by':'abutron_quant_demo_dispatch_v3',
  'broker_risk_and_protection_enforced_by':'apex_portfolio_guard_v3_and_native_MT5_V3',
  'orders_authorized_by_tradingagents':0,
  'tradingagents_can_veto_validated_quant_entry':False,
  'new_native_ledger_records':0,
  'native_broker_ack_not_inferred_from_submission':True}
 try:
  native.run('dispatch')
  after=read_ledger()
  if after<before:raise RuntimeError('LEDGER_ATTEMPT_COUNTER_DECREASED')
  doc['new_native_ledger_records']=after-before
  doc['status']='DISPATCHER_INVOKED_DEFERRED_TO_MODEL_AND_RISK'
 except Exception as e:
  doc['status']='BROKER_NATIVE_DISPATCH_EXCEPTION_RECONCILIATION_REQUIRED'
  doc['error']=type(e).__name__+':'+str(e)[:130]
  emit(doc);raise
 emit(doc)
if __name__=='__main__':
 parser=argparse.ArgumentParser()
 modes=parser.add_mutually_exclusive_group(required=True)
 modes.add_argument('--inspect',action='store_true')
 modes.add_argument('--dispatch',action='store_true')
 args=parser.parse_args();run('inspect' if args.inspect else 'dispatch')
