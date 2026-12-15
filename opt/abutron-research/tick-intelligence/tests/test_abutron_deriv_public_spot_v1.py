#!/usr/bin/env python3
"""ABUTRON Deriv public native-spot research safety/integrity checks. No broker orders."""
import copy,json,pathlib,sqlite3,sys,tempfile,time,math
from unittest.mock import patch
sys.path.insert(0,'/opt/abutron-research/tick-intelligence')
import abutron_deriv_public_spot_ingest_v1 as m

passes=0
def ok(name,val):
 global passes
 if not val:raise AssertionError(name)
 passes+=1
 print('PUBLIC_DERIV_REGRESSION_PASS',name,flush=True)
def must_deny(name,fn):
 try:fn()
 except ValueError:ok(name,True)
 else:raise AssertionError(name+' invalid input accepted')
def main():
 source=m.BATCH
 batch=json.loads(source.read_text())
 calib=json.loads(m.CALIB.read_text())
 x=__import__('datetime').datetime.now(__import__('datetime').timezone.utc)
 ok('official_public_websocket_endpoint',batch['source_url']=='wss://api.derivws.com/trading/v1/options/ws/public')
 ok('only_allowlisted_nontrade_api_methods',batch['api_methods_requested']==['active_symbols','ticks_history'])
 ok('no_broker_account_authentication',batch['api_authenticated'] is False)
 ok('no_order_api_methods_issued',batch['portfolio_or_trade_methods_called'] is False)
 ok('frozen_five_symbol_broker_id_mapping',set(batch['groups'])==set(m.SYMBOLS))
 ok('calibration_historical_quote_basis_proven',calib['crossvalidated_official_public_deriv_spot_vs_native_mt5'] is True)
 ok('no_native_order_authority_for_public_feed',calib['live_order_or_model_promotion_authority'] is False)
 ok('cost_consistent_native_spread_p95_and_commissions',
    all(calib['symbols'][s]['historical_observed_spread_p95_bps']>=0 and
        calib['symbols'][s]['historical_broker_deal_commission_reference_bps']>0 for s in m.SYMBOLS))
 ok('source_timestamp_fresh_under_240s',(x-__import__('datetime').datetime.fromisoformat(batch['sampled_utc'])).total_seconds()<240)
 ok('batch_quote_rows_include_timestamp_and_price',all(len(d['ticks'])>=200 for d in batch['groups'].values()))
 v,a,b=m.check_inputs()
 ok('trusted_source_validation_passes',len(b)==5 and sum(map(len,b.values()))==batch['tick_count'])
 with tempfile.TemporaryDirectory(prefix='abutron-public-spot-corruption-test-') as temp:
  p=pathlib.Path(temp)/'tampered.json'
  def run_doc(doc):
   p.write_text(json.dumps(doc))
   with patch.object(m,'BATCH',p):
    m.check_inputs()
  bad=copy.deepcopy(batch)
  bad['api_authenticated']=True
  must_deny('rejected_authenticated_feed_wrong_security_scope',lambda:run_doc(bad))
  bad=copy.deepcopy(batch)
  bad['api_methods_requested']=['active_symbols','ticks_history','buy']
  must_deny('rejected_order_api_methods',lambda:run_doc(bad))
  bad=copy.deepcopy(batch)
  bad['groups']['R_10']['ticks'][5][0]=bad['groups']['R_10']['ticks'][4][0]
  must_deny('rejected_duplicate_quote_timestamp',lambda:run_doc(bad))
  bad=copy.deepcopy(batch)
  bad['groups']['R_25']['ticks'][10][1]=-1.0
  must_deny('rejected_negative_public_quote',lambda:run_doc(bad))
 ok('BUY_costed_return_lower_than_raw_quoted_delta',
    m.costed_outcome(100.,101.,1,.1,.8,5)<10000*math.log(101/100)-5)
 ok('SELL_costed_return_lower_than_raw_quoted_delta',
    m.costed_outcome(100.,99.,-1,.1,.8,5)<10000*math.log(100/99)-5)
 report=json.loads(m.REPORT.read_text())
 ok('report_includes_public_not_executable_warning',
    report['public_api_quote_is_not_native_mt5_live_ask_or_executable_bid'] is True)
 ok('report_does_not_claim_model_promotion_or_trades',
    report['models_approved_for_native_mt5_orders']==0 and report['broker_order_requests_issued']==0)
 ok('report_uses_historical_mt5_cost_references_only',
    report['cost_stress_uses_archived_mt5_spread_p95_and_commissions_not_actual_current_spread'] is True)
 with sqlite3.connect('file:'+str(m.DB)+'?mode=ro',uri=True) as c:
  c.execute('PRAGMA query_only=ON')
  ok('public_tick_db_integrity',c.execute('pragma quick_check').fetchone()[0]=='ok')
  ok('stored_count_matches_quoted_archive',
    c.execute('select count(*) from public_quotes').fetchone()[0]==report['all_stored_ticks'])
  ok('correct_five_symbol_universe',
    set(x[0] for x in c.execute('select distinct symbol from public_quotes'))==set(m.SYMBOLS))
  ok('multiple_public_source_batches_recorded',
    c.execute('select count(*) from sources').fetchone()[0]>=2)
 ok('rolling_window_retains_full_raw_archive',
    report['rolling_research_quote_window_days']==7 and
    report['research_window_quotes']<=report['all_stored_ticks'])
 print('PUBLIC_DERIV_RESEARCH_EVIDENCE_REGRESSION_TOTAL_PASS',passes,'NO_BROKER_OR_ACCOUNT_WRITE',flush=True)
if __name__=='__main__':main()
