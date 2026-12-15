#!/usr/bin/python3
"""ABUTRON APEX — Deriv + FP Markets signal-to-order attribution.
Evidence-only, never a source of order authorization or P&L forecasting.
Reads production JSON only; writes staging diagnostics only.
"""
from __future__ import annotations
import argparse
from collections import Counter
import datetime as dt
import json
import os
from pathlib import Path
import stat
import time
import sqlite3
import tempfile

ROOTS={
 'fp_scan':Path('/var/lib/abutron-fp-scanner/partial-latest.json'),
 'fp_ai':Path('/var/lib/abutron-fp-scanner/ai/latest.json'),
 'fp_router':Path('/var/lib/abutron-fp-execution/order-router/latest.json'),
 'fp_broker':Path('/var/lib/apex/operator-live/fp-native-history.json'),
 'deriv_scan':Path('/var/lib/apex/operator-live/native-scanner.json'),
 'deriv_router':Path('/var/lib/apex-client-feed/execution-router/summary.json'),
}
EXPECTED_FP={'XAUUSD','BTCUSD','EURUSD','GBPUSD','USDJPY','AUDUSD',
             'US100','US30','SP500','GER40','USOIL','USDCHF','NZDUSD'}
SCHEMA='abutron.apex.signal.attribution.readonly.v1'
FP_TRADEABLE=('BUY','SELL')
def utc():
 return dt.datetime.now(dt.timezone.utc).isoformat()
def iso_seconds(s):
 obj=dt.datetime.fromisoformat(str(s).replace('Z','+00:00'))
 if obj.tzinfo is None:raise ValueError('UNTRUSTED_NAIVE_TIMESTAMP')
 return obj.timestamp()
def read_verified(name,now,paths=None):
 p=(paths or ROOTS)[name]
 st=p.lstat()
 if not stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode):
  raise ValueError('NONREGULAR_INPUT_'+name)
 if st.st_size<100 or st.st_size><num>:
  raise ValueError('SOURCE_SIZE_INVALID_'+name)
 if not -10<=now-st.st_mtime<=135:
  raise ValueError('SOURCE_STALE_'+name)
 with p.open('rb') as f:
  data=f.read(<num>)
  post=os.fstat(f.fileno())
 if st.st_ino!=post.st_ino or st.st_size!=post.st_size or st.st_mtime_ns!=post.st_mtime_ns:
  raise ValueError('SOURCE_RACE_'+name)
 obj=json.loads(data)
 if not isinstance(obj,dict):raise ValueError('SCHEMA_NOT_OBJECT_'+name)
 return obj
def classify_hold(reason):
 reason=str(reason or '')
 if 'CONFLICT' in reason.upper() or 'higher TF conflict' in reason:
  return 'HIGHER_TIMEFRAME_CONFLICT'
 if 'M5_MIXED' in reason or reason.startswith('M5 mixed'):
  return 'M5_DIRECTION_MIXED'
 if 'WEAK' in reason or 'BODY' in reason:
  return 'M5_WEAK_CANDLE'
 if 'DRIFT' in reason or 'PRICE_MOVED' in reason or 'OVEREXTENDED' in reason or 'CHASED' in reason:
  return 'ENTRY_TOO_LATE_OR_EXTENDED'
 if 'SPIKE' in reason.upper():return 'SPIKE_MODEL_UNVALIDATED'
 return 'OTHER_HOLD'
def analyse(doc,now=None):
 now=time.time() if now is None else now
 f,ai,router,broker,ds,dr=[doc[k] for k in ('fp_scan','fp_ai','fp_router','fp_broker','deriv_scan','deriv_router')]
 if not (f.get('schema')=='abutron.fpmarkets.apex.scanner.partial.readonly.v1'
         and f.get('status')=='FP_SCANNER_PARTIAL_READONLY'
         and ai.get('schema')=='abutron.fpmarkets.apex.ai_selective_tradingagents.v1'
         and ai.get('status')=='FP_AI_RESEARCH_ONLY'
         and router.get('schema')=='abutron.fpmarkets.execution.single_writer.preflight.v1'
         and broker.get('history_verified_from_mt5') is True
         and broker.get('broker')=='FP Markets'
         and broker.get('environment')=='DEMO'
         and ds.get('schema')=='apex.scanner.shadow.v1'
         and dr.get('schema')=='abutron.apex.native.router.summary.v1'):
  raise ValueError('SCHEMA_OR_BROKER_ATTESTATION_MISMATCH')
 for obj,field,max_age in ((f,'checked_at_utc',140),(ai,'reviewed_at_utc',220),
                           (router,'checked_at_utc',130),(broker,'generated_at_utc',140),
                           (ds,'generated_at_utc',140),(dr,'checked_at_utc',130)):
  if not -20<=now-iso_seconds(obj.get(field))<=max_age:
   raise ValueError('STALE_OR_FUTURE_'+field)
 if any(obj.get('orders_enabled') is not False for obj in (f,ai,ds)):
  raise ValueError('SCANNER_RESEARCH_AUTHORITY_INVALID')
 if f.get('execution_authorized') is not False or ai.get('execution_authorized') is not False:
  raise ValueError('AI_UNEXPECTED_EXECUTION_AUTHORITY')
 if router.get('account')!='FP Markets DEMO' or broker.get('account_masked')!='••••0512':
  raise ValueError('FP_ACCOUNT_IDENTITY_MISMATCH')
 if router.get('broker_pending_orders')!=broker.get('pending_orders_count'):
  raise ValueError('FP_PENDING_ORDERS_MISMATCH')
 if router.get('broker_positions')!=broker.get('open_positions_count'):
  raise ValueError('FP_POSITION_COUNT_MISMATCH')
 if router.get('router_mode') not in ('ARMED','DISARMED'):
  raise ValueError('FP_ROUTER_MODE_UNVERIFIED')
 pos=broker.get('positions')
 if not isinstance(pos,list) or len(pos)!=broker['open_positions_count']:
  raise ValueError('BROKER_POSITION_LIST_INVALID')
 open_symbols=set()
 for p in pos:
  name=p.get('symbol')
  if not isinstance(name,str) or name in open_symbols:
   raise ValueError('BROKER_POSITION_DUPLICATE_OR_INVALID')
  if not isinstance(p.get('stop_loss'),(int,float)) or p['stop_loss']<=0 or not isinstance(p.get('take_profit'),(int,float)) or p['take_profit']<=0:
   raise ValueError('BROKER_UNPROTECTED_POSITION')
  open_symbols.add(name)
 if set(router.get('occupied_native_symbols',[]))!=open_symbols:
  raise ValueError('FP_OCCUPANCY_EVIDENCE_CONFLICT')
 instruments=f.get('instruments')
 if not isinstance(instruments,list) or len(instruments)!=13 or {x.get('symbol') for x in instruments}!=EXPECTED_FP:
  raise ValueError('FP_SCANNER_UNIVERSE_INVALID')
 ai_decisions=ai.get('decisions')
 if not isinstance(ai_decisions,list) or {x.get('symbol') for x in ai_decisions}!=EXPECTED_FP:
  raise ValueError('FP_AI_COVERAGE_INVALID')
 ai_map={r['symbol']:r for r in ai_decisions}
 if any(r.get('execution_authorized') is not False for r in ai_decisions):
  raise ValueError('FP_AI_TRADE_AUTHORITY_INVALID')
 seen=set();results=[];fp_counts=Counter()
 # The authoritative native occupancy mapping for the already-attested
 # FP-Demo-0512 broker session is intentionally obtained from read-only
 # underlying native feed; AI cannot supply mappings.
 source=doc['fp_feed']
 if not (source.get('schema')=='abutron.fpmarkets.native.partial.readonly.v1'
         and source.get('account_mode')=='DEMO'
         and source.get('broker_server')=='FPMarketsSC-Demo'
         and source.get('execution_enabled') is False):
  raise ValueError('FP_NATIVE_MAPPING_UNTRUSTED')
 for item in instruments:
  sym=item['symbol']
  native=(source.get('mapping',{}).get(sym) or {}).get('actual')
  if item.get('available') is True and (not isinstance(native,str) or not native):
   raise ValueError('FP_MAPPED_SYMBOL_MISSING_'+sym)
  if native in seen:raise ValueError('FP_NATIVE_ALIAS_DUPLICATED')
  seen.add(native)
  direction=item.get('proposal')
  dec=ai_map[sym]
  if dec.get('m5_closed_bar')!=item.get('m5_closed_bar') or dec.get('scanner_proposal')!=direction:
   category='REVIEW_CANDLE_MISMATCH'
  elif direction not in FP_TRADEABLE:
   category=classify_hold(item.get('reason'))
  elif (dec.get('ai')!='PASS' or dec.get('research_direction')!=direction
        or ai.get('research_all_positive',0)<1):
   category='AWAITING_OR_REJECTED_BY_AI'
  elif native in open_symbols:
   category='AI_AGREED_ALREADY_HELD'
  else:
   category='AI_AGREED_UNOCCUPIED_RESEARCH_SIGNAL'
  fp_counts[category]+=1
  results.append({'symbol':sym,'native_symbol':native,'scanner_proposal':direction,
    'm5_closed_bar':item.get('m5_closed_bar'),'ai':dec.get('ai'),
    'category':category,'occupied_in_native_broker':native in open_symbols,
    'is_broker_authorized_order':False})
 if len(results)!=13:raise ValueError('FP_ANALYSIS_INCOMPLETE')
 d_instruments=ds.get('instruments')
 if not isinstance(d_instruments,list) or len(d_instruments)!=13:raise ValueError('DERIV_13_SYMBOLS_NOT_VERIFIED')
 deriv_counts=Counter()
 for i in d_instruments:
  prop=i.get('proposal')
  deriv_counts['SCANNER_'+prop if prop in FP_TRADEABLE else classify_hold(i.get('reason'))]+=1
 if sum(deriv_counts.values())!=13:raise ValueError('DERIV_COUNTER_MISMATCH')
 if dr.get('mode') not in ('dispatch','inspect'):raise ValueError('DERIV_ROUTER_MODE_MISMATCH')
 ret={
  'schema':SCHEMA,'generated_at_utc':utc(),'mode':'BROKER_NATIVE_DECISION_ATTRIBUTION_READONLY',
  'FP Markets':{'account':'••••0512','native_positions':len(open_symbols),
    'scanned':13,'outcome_counts':dict(fp_counts),'proposals':results,
    'router_mode':router['router_mode'],'router_blockers':router.get('blockers',[]),
    'broker_reconciliation_verified':broker['history_verified_from_mt5'] is True},
  'Deriv':{'scanned':13,'outcome_counts':dict(deriv_counts),
    'proposals':[{'symbol':i.get('symbol'),'m5_closed_bar':i.get('last_closed_m5'),
                  'proposal':i.get('proposal'),
                  'category':'SCANNER_'+i['proposal'] if i.get('proposal') in FP_TRADEABLE else classify_hold(i.get('reason')),
                  'is_broker_authorized_order':False} for i in d_instruments],
    'native_order_router_status':dr.get('status'),'fresh_research_candidates':dr.get('fresh_research_candidates'),
    'accounts_dispatch_authorized':dr.get('accounts_dispatch_authorized'),
    'new_order_count_in_snapshot':dr.get('orders_submitted')},
  'strategy_profitability_verified':False,'false_positive_rate_verified':False,
  'orders_enabled':False,'execution_authorized':False,'account_controls_modified':False,
  'production_router_modified':False,'positions_modified':False}
 return ret
def run(paths=None,now=None):
 now=time.time() if now is None else now
 docs={k:read_verified(k,now,paths) for k in ROOTS}
 # The fp account ID is a production-verified existing constant, obtained
 # from exact approved account and checked again through the feed schema.
 p=Path('/var/lib/abutron-fpmarkets-feed/partial/35b81a287b6a030f2f46ff426b135e6c.json')
 doc=json.loads(p.read_text())
 if not 0<=now-p.stat().st_mtime<=145:raise ValueError('FP_NATIVE_PARTIAL_FEED_STALE')
 docs['fp_feed']=doc
 return analyse(docs,now)
def publish(report,root):
    """Own research-only audit state; never writes any broker or order path."""
    root=Path(root)
    if root.is_symlink():raise ValueError('RESEARCH_ROOT_IS_SYMLINK')
    root.mkdir(parents=True,exist_ok=True,mode=0o750)
    if root.is_symlink() or not root.is_dir():raise ValueError('RESEARCH_ROOT_INVALID')
    dbfile=root/'decision-events.sqlite3'
    if dbfile.is_symlink():raise ValueError('JOURNAL_IS_SYMLINK')
    conn=sqlite3.connect(str(dbfile),timeout=8,isolation_level=None)
    try:
        conn.execute('PRAGMA busy_timeout=8000')
        conn.execute('PRAGMA journal_mode=WAL')
        conn.execute('PRAGMA synchronous=FULL')
        conn.executescript('''CREATE TABLE IF NOT EXISTS decisions(
          broker TEXT NOT NULL,
          symbol TEXT NOT NULL,
          closed_m5_utc INTEGER NOT NULL,
          side TEXT NOT NULL,
          category TEXT NOT NULL,
          first_observed_utc TEXT NOT NULL,
          PRIMARY KEY(broker,symbol,closed_m5_utc,side,category)
        ) WITHOUT ROWID;''')
        conn.execute('BEGIN IMMEDIATE')
        count=0
        try:
            for broker,items in (('Deriv',report['Deriv']['proposals']),
                                ('FP Markets',report['FP Markets']['proposals'])):
                for item in items:
                    candle=item['m5_closed_bar']
                    if type(candle) is not int or candle<=0 or candle>time.time():
                        raise ValueError('UNTRUSTED_M5_RESEARCH_TIMESTAMP')
                    side=item['proposal'] if broker=='Deriv' else item['scanner_proposal']
                    if side not in ('BUY','SELL','HOLD'):raise ValueError('BAD_RESEARCH_PROPOSAL')
                    conn.execute('INSERT OR IGNORE INTO decisions VALUES(?,?,?,?,?,?)',
                       (broker,item['symbol'],candle,side,item['category'],report['generated_at_utc']))
                    count+=1
            conn.execute('COMMIT')
        except BaseException:
            conn.execute('ROLLBACK')
            raise
        if conn.execute('PRAGMA quick_check').fetchone()[0]!='ok':
            raise ValueError('AUDIT_JOURNAL_INTEGRITY_FAILED')
        report['audit_event_attempts']=count
        report['audit_events_total']=conn.execute('SELECT count(*) FROM decisions').fetchone()[0]
    finally:conn.close()
    doc=root/'latest.json'
    if doc.is_symlink():raise ValueError('RESEARCH_OUTPUT_SYMLINK')
    fd,tmp=tempfile.mkstemp(dir=str(root),prefix='.research-attribution-')
    try:
        with os.fdopen(fd,'w') as stream:
            json.dump(report,stream,sort_keys=True,indent=2,allow_nan=False)
            stream.flush();os.fsync(stream.fileno())
        os.chmod(tmp,0o640)
        os.replace(tmp,doc)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)

def publish_unavailable(root,reason):
    root=Path(root)
    if root.is_symlink():raise ValueError('RESEARCH_ROOT_IS_SYMLINK')
    root.mkdir(parents=True,exist_ok=True,mode=0o750)
    target=root/'latest.json'
    if target.is_symlink():raise ValueError('RESEARCH_OUTPUT_SYMLINK')
    payload={'schema':SCHEMA,'generated_at_utc':utc(),
      'mode':'WAITING_FOR_FRESH_BROKER_EVIDENCE',
      'reason':str(reason)[:100],'orders_enabled':False,
      'execution_authorized':False,'strategy_profitability_verified':False,
      'account_controls_modified':False,'production_router_modified':False,
      'positions_modified':False}
    fd,tmp=tempfile.mkstemp(dir=str(root),prefix='.blocked-attribution-')
    try:
        with os.fdopen(fd,'w') as f:
            json.dump(payload,f,sort_keys=True,allow_nan=False)
            f.flush();os.fsync(f.fileno())
        os.chmod(tmp,0o640);os.replace(tmp,target)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
    return payload

if __name__=='__main__':
 parser=argparse.ArgumentParser()
 parser.add_argument('--out',type=Path,default=None)
 args=parser.parse_args()
 try:
    out=run()
 except (ValueError,OSError) as ex:
    reason=str(ex)
    transient=reason.startswith(('SOURCE_STALE_','SOURCE_RACE_','STALE_OR_FUTURE_')) or reason=='FP_NATIVE_PARTIAL_FEED_STALE'
    if not transient or args.out is None:raise
    out=publish_unavailable(args.out,reason)
    print(json.dumps({'status':out['mode'],'reason':reason,
                      'orders_enabled':False},sort_keys=True))
    raise SystemExit(0)
 if args.out is not None:publish(out,args.out)
 print(json.dumps({'status':out['mode'],'FP':out['FP Markets']['outcome_counts'],
   'Deriv':out['Deriv']['outcome_counts'],'orders_enabled':False,
   'research_events':out.get('audit_events_total')},sort_keys=True))
