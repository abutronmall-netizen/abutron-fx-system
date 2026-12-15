#!/usr/bin/env python3
"""ABUTRON native tick provenance/cost edge-case regression: isolated test inputs."""
import copy,datetime as dt,hashlib,json,pathlib,sqlite3,sys,tempfile
from unittest.mock import patch
sys.path.insert(0,'/opt/abutron-research/tick-intelligence')
import abutron_tick_intelligence_v1 as m

def ok(label,test):
 assert test,label
 print('TICK_REGRESSION_PASS',label,flush=True)

def fixture(path,replace=None):
 timepoint=int(dt.datetime(2026,11,6,23,0,tzinfo=dt.timezone.utc).timestamp())
 lines=['ABUTRON_DERIV_TICKS_READONLY_V1','a'*32,'<num>','Deriv-Demo',
        str(timepoint),'DEMO','\t'.join(m.HEADER)]
 start=(timepoint-240)*1000
 for i in range(75):
  bid=100.+.001*i;ask=bid+.01
  lines.append('\t'.join((m.SYM[0],str(start+i*2000),str(bid),str(ask),'0','6')))
 lines.append('END\t75\t0')
 if replace:
  line,new=replace
  lines[line]=new
 path.write_text('\n'.join(lines)+'\n')
 return path

def main():
 root=m.SOURCE_DIR
 files=list(m.ARCHIVES)
 read=[]
 for f in files:
  d,rows=m.read_source(root/f,root,m.ARCHIVES[f])
  read.append((d,rows))
 ok('immutable_mql5_archive_sha256_provenance',len(read)==2)
 ok('native_two_exports_same_exact_account_id',
    len(set(meta['source_account_hash'] for meta,rows in read))==1)
 ok('native_two_exports_same_session_nonce',
    len(set(meta['source_session_hash'] for meta,rows in read))==1)
 ok('total_archival_native_quotes_17883',
    sum(len(rows) for _,rows in read)==17883)
 ok('recovered_V50_produces_five_instruments',
    len({r[0] for _,rows in read for r in rows})==5)
 with tempfile.TemporaryDirectory(prefix='abutron-tick-isolated-tests-') as tmp:
  base=pathlib.Path(tmp);p=base/'sample.tsv'
  fixture(p)
  d,rows=m.read_source(p,base)
  ok('fixture_valid_mt5_native_source',len(rows)==75 and d['ticks']==75)
  def fails(label,fn):
   try:fn()
   except ValueError:ok(label,True)
   else:raise AssertionError(label)
  fails('fixed_sha256_rejects_tampering',lambda:m.read_source(p,base,'f'*64))
  fixture(p)
  lines=p.read_text().splitlines();lines[3]='Wrong-Server';p.write_text('\n'.join(lines)+'\n')
  fails('rejects_wrong_demo_broker_server',lambda:m.read_source(p,base))
  fixture(p)
  lines=p.read_text().splitlines();lines[2]='<num>';p.write_text('\n'.join(lines)+'\n')
  fails('rejects_wrong_account_suffix',lambda:m.read_source(p,base))
  fixture(p)
  lines=p.read_text().splitlines();lines=lines[:-1];p.write_text('\n'.join(lines)+'\n')
  fails('rejects_partial_export_missing_END',lambda:m.read_source(p,base))
  fixture(p)
  lines=p.read_text().splitlines();parts=lines[10].split('\t');parts[3]='0.001';lines[10]='\t'.join(parts)
  p.write_text('\n'.join(lines)+'\n')
  fails('rejects_ask_below_bid',lambda:m.read_source(p,base))
  fixture(p)
  lines=p.read_text().splitlines();lines[10]=lines[9];p.write_text('\n'.join(lines)+'\n')
  fails('rejects_duplicate_native_tick_timestamp',lambda:m.read_source(p,base))
  fixture(p)
  d,rows=m.read_source(p,base)
  c=sqlite3.connect(':memory:')
  c.executescript('create table ticks(symbol text,time_msc integer,bid real,ask real,origin_sha256 text,primary key(symbol,time_msc)); create table sources(sha256 text primary key,schema text,collected_utc text,source_session_hash text,source_account_hash text,native_export_errors integer,source_rows integer,ingested_utc text);')
  r=m.ingest(c,[(d,rows)])
  ok('source_ingestion_counts_first_run',r==(75,0))
  r=m.ingest(c,[(d,rows)])
  ok('source_ingestion_idempotent_second_run',r==(0,0))
  mutated=copy.deepcopy(d);mutated['sha256']='b'*64
  first=rows[0];conflict=(first[0],first[1],first[2]+.01,first[3]+.01,mutated['sha256'])
  fails('cross_source_tick_price_conflict_refused',
      lambda:m.ingest(c,[(mutated,[conflict])]))
  ok('conflicted_import_rolled_back',c.execute('select count(*) from ticks').fetchone()[0]==75)
  c.close()
  assert m.outcome((0,100.,100.01),(60000,100.2,100.21),1,1.,5.) < 10000*__import__('math').log(100.2/100)-6.
  ok('BUY_pays_ASK_and_sells_BID',True)
  assert m.outcome((0,100.,100.01),(60000,99.8,99.81),-1,1.,5.) < 10000*__import__('math').log(100/99.8)-6.
  ok('SELL_receives_BID_and_covers_ASK',True)
 native=m.independent_native_fill_slippage_evidence()
 ok('native_order_fill_arithmetic_audit_valid',
    native['current_audit_verified'] and native['verified_sample_count']>=4)
 ok('native_execution_slippage_not_misused_to_reduce_stress',
    native['slippage_stress_remains_conservative_not_reduced_by_favorable_samples'])
 p=m.REPORT
 report=json.loads(p.read_text())
 ok('published_tick_research_has_zero_trading_authority',
    report['strategy_promotion_approved_count']==report['new_broker_orders']==0)
 ok('published_tick_source_explicitly_historical',
    report['native_tick_age_seconds']>600 and
    report['status']=='HISTORICAL_TICK_RESEARCH_ACTIVE_LIVE_NATIVE_CAPTURE_NOT_VERIFIED')
 ok('published_model_universe_30_and_five_symbols',
    report['model_symbol_candidates']==30 and report['instruments']==5)
 print('TICK_INTELLIGENCE_INTEGRITY_REGRESSION_COMPLETE',23,
       'NO_BROKER_WRITE_NO_EXECUTION_POLICY_WRITE',flush=True)
if __name__=='__main__':main()
