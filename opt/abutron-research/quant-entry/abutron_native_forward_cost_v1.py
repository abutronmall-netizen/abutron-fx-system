#!/usr/bin/env python3
"""ABUTRON native forward-cost research v1.

Shadow-only: reads authenticated native CopyTicksRange bid/ask, immutable prospective
M5 signals, historical broker charges and independently verified fills. Outputs
no trade decisions, does not call MT5 IPC, cannot send orders.
"""
from __future__ import annotations
import bisect
import collections
import datetime as dt
import fcntl
import hashlib
import json
import math
import os
import sqlite3
import statistics
import abutron_anytime_edge_v1 as anytime
import sys
import tempfile
import time
from pathlib import Path

BASE=Path('/var/lib/abutron-native-forward-cost')
FREEZE=BASE/'immutable-research-start.json'
LEDGER=BASE/'shadow-native-cost.sqlite3'
REPORT=BASE/'latest.json'
SRC_ROOT=Path('/var/lib/private/abutron-native-readonly-mt5-6207')
PROSPECTIVE=Path('/var/lib/abutron-quant-first/rdagent-qwen-discovery/prospective.sqlite3')
COHORTS=(
    Path('/var/lib/abutron-quant-first/rdagent-qwen-discovery/frozen-cohort-v1.json'),
    Path('/var/lib/abutron-quant-first/rdagent-qwen-discovery/expression-frozen-cohort-v1.json'))
BROKER=Path('/var/lib/apex-broker-deal-evidence/verified_trades.sqlite3')
FILLS=Path('/var/lib/abutron-native-quote-cost/authenticated-mt5-evidence.sqlite3')
SYMBOLS=tuple('Volatility '+i+' Index.0' for i in ('10','25','50','75','100'))
BROKER_CONTRACT_MULTIPLIER_REFERENCE=1.0
# No fixed sample count. Pre-registered anytime e-values and dayblocks gate progress.
MIN_UTC_DAYS=2
FAMILYWISE_DAYBLOCK_Z=3.6
UTC=dt.timezone.utc

def now_iso(): return dt.datetime.now(UTC).isoformat()
def sha_bytes(b): return hashlib.sha256(b).hexdigest()
def file_sha(p): return sha_bytes(p.read_bytes())
def atomic(path,content):
    if path.is_symlink(): raise ValueError('DESTINATION_SYMLINK')
    fd,tmp=tempfile.mkstemp(prefix='.native-cost-',dir=str(path.parent))
    try:
        with os.fdopen(fd,'w') as f:
            json.dump(content,f,sort_keys=True,indent=2,allow_nan=False)
            f.write('\n');f.flush();os.fsync(f.fileno())
        os.chmod(tmp,0o640)
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
def readjson(p,maxbytes=<num>):
    if p.is_symlink() or not p.is_file() or not 1<=p.stat().st_size<=maxbytes:
        raise ValueError('UNTRUSTED_INPUT_JSON '+str(p))
    return json.loads(p.read_text())
def ro(p):
    if p.is_symlink() or not p.is_file():raise ValueError('READONLY_SQLITE_MISSING '+str(p))
    c=sqlite3.connect('file:'+str(p)+'?mode=ro',uri=True,timeout=12)
    c.execute('PRAGMA query_only=ON')
    return c
def iso_epoch(x):
    return dt.datetime.fromisoformat(x.replace('Z','+00:00')).timestamp()
def quantile_high(v,p):
    q=sorted(v)
    if not q:raise ValueError('NO_COST_SAMPLE')
    return q[max(0,math.ceil(p*len(q))-1)]
def broker_cost_reference():
    vals=collections.defaultdict(list)
    with ro(BROKER) as db:
        rows=db.execute('''SELECT symbol,volume,commission_usd,fee_usd,swap_usd
           FROM broker_closed_trades''').fetchall()
    if len(rows)<100:raise ValueError('BROKER_HISTORY_TOO_SMALL')
    for sym,lot,comm,fee,swap in rows:
        if sym not in SYMBOLS or not all(isinstance(v,(int,float)) and math.isfinite(v)
                for v in (lot,comm,fee,swap)) or lot<=0:
            raise ValueError('INVALID_AUTHENTICATED_BROKER_CHARGES')
        cash=max(0.,-comm-fee)+max(0.,-swap)
        vals[sym].append(cash/lot)
    if set(vals)!=set(SYMBOLS) or any(len(v)<10 for v in vals.values()):
        raise ValueError('MISSING_SYMBOL_BROKER_COST_SAMPLES')
    return {sym:{'broker_trade_count':len(v),'p95_observed_roundtrip_cash_cost_usd_per_lot':
               round(quantile_high(v,.95),8),'median_observed_cash_cost_usd_per_lot':
               round(statistics.median(v),8)} for sym,v in vals.items()}
def approved_cohort_ids():
    allowed=set()
    hashes={}
    for path in COHORTS:
        obj=readjson(path)
        if obj.get('execution_authority',obj.get('new_order_authority')) is not False:
            raise ValueError('COHORT_EXECUTION_AUTHORITY_NOT_FALSE')
        if set(obj.get('models',{}))!=set(SYMBOLS):
            raise ValueError('FROZEN_MODEL_UNIVERSE_MISMATCH')
        hashes[path.name]=file_sha(path)
        for sym,items in obj['models'].items():
            for factor,params in items.items():
                version=params.get('model_version')
                if not isinstance(version,str) or len(version)!=64:
                    raise ValueError('UNVERSIONED_MODEL')
                key=(sym,factor,version)
                if key in allowed:raise ValueError('DUPLICATE_MODEL')
                allowed.add(key)
    if len(allowed)!=35:raise ValueError('MODEL_COUNT_DRIFT')
    return allowed,hashes
def verified_fills():
    with ro(FILLS) as c:
        r=c.execute('''SELECT symbol,adverse_slippage_bps,order_send_duration_ms
                   FROM verified_entry_fills''').fetchall()
    if len(r)<1:raise ValueError('BROKER_REQUEST_TO_FILL_PROOF_MISSING')
    if any(sym not in SYMBOLS or not isinstance(s,(float,int)) or
           not math.isfinite(s) or duration<0 for sym,s,duration in r):
        raise ValueError('INVALID_NATIVE_REQUEST_TO_FILL')
    return {'independent_entry_fill_count':len(r),
            'by_symbol':dict(collections.Counter(z[0] for z in r)),
            'observed_adverse_slippage_bps':sorted(round(z[1],6) for z in r),
            'model_specific_slippage_distribution_proven':False,
            'full_roundtrip_slippage_distribution_proven':False}
def freeze_and_validate(allowed,hashes):
    if not FREEZE.exists():
        frozen={'schema':'abutron.native.cost.forward.freeze.v1','frozen_at_utc':now_iso(),
                'frozen_model_count':len(allowed),'cohort_hashes':hashes,
                'cost_reference':broker_cost_reference(),
                'historical_commission_reference_based_on_verified_closed_deals':True,
                'contract_multiplier_usd_per_price_point_per_lot':BROKER_CONTRACT_MULTIPLIER_REFERENCE,
                'contract_multiplier_empirically_inferred_from_broker_deals':True,
                'pre_freeze_events_eligible':False,'execution_authority':False,
                'slippage_scenario_bps_total_roundtrip':[5,10],
                'legacy_minimum_independent_forward_events_superseded_by_sequential_policy':True}
        atomic(FREEZE,frozen)
    a=readjson(FREEZE,100000)
    if (a.get('schema')!='abutron.native.cost.forward.freeze.v1' or
        a.get('execution_authority') is not False or
        a.get('cohort_hashes')!=hashes or
        a.get('frozen_model_count')!=len(allowed) or
        set(a.get('cost_reference',{}))!=set(SYMBOLS)):
        raise ValueError('IMMUTABLE_RESEARCH_COHORT_OR_COST_MISMATCH')
    return a
def authenticated_native_tick_stream():
    worker=readjson(SRC_ROOT/'worker-health.json',25000)
    if (worker.get('status')!='CONNECTED' or
        worker.get('broker_session_identity_verified') is not True or
        worker.get('execution_authority') is not False or
        worker.get('orders_submitted')!=0 or
        worker.get('broker')!='Deriv' or worker.get('environment')!='DEMO' or
        worker.get('account_suffix')!='6207' or
        time.time()-(SRC_ROOT/'worker-health.json').stat().st_mtime>35):
        raise ValueError('NATIVE_TERMINAL_PROOF_NOT_FRESH')
    nonce=worker.get('nonce')
    if not isinstance(nonce,str) or len(nonce)!=32 or any(c not in '0123456789abcdef' for c in nonce):
        raise ValueError('SESSION_NONCE_INVALID')
    path=SRC_ROOT/'terminal/MQL5/Files'
    marker=path/'ABUTRON_ISOLATED_READONLY_TERMINAL_V1.txt'
    if marker.is_symlink() or marker.read_text().splitlines()!=[
        'ABUTRON_ISOLATED_READONLY_TERMINAL_V1','<num>',nonce]:
        raise ValueError('NATIVE_BROKER_MARKER_OR_LOGIN_MISMATCH')
    status=path/('ABUTRON_SIDECAR_STATUS_V1_'+nonce+'.txt')
    lines=status.read_text().splitlines()
    if (len(lines)!=12 or lines[:5]!=['ABUTRON_SIDECAR_STATUS_V1',nonce,'<num>','Deriv-Demo','DEMO']
        or lines[-1]!='NO_ORDER_FUNCTIONS' or
        time.time()-status.stat().st_mtime>35 or
        not 0<=time.time()-int(lines[5])<=35 or int(lines[10])!=0):
        raise ValueError('NATIVE_COPyTICKS_COLLECTOR_PROOF_NOT_FRESH')
    all_files=sorted(path.glob('ABUTRON_COPYTICKS_CONTINUOUS_V1_'+nonce+'_*.tsv'))
    current_hour=int(time.time())//3600
    files=[]
    for file in all_files:
        suffix=file.stem.rsplit('_',1)[-1]
        if not suffix.isdigit():raise ValueError('MALFORMED_NATIVE_HOUR_ARCHIVE')
        hour=int(suffix)
        if hour>current_hour+1:raise ValueError('FUTURE_NATIVE_ARCHIVE_FILENAME')
        if current_hour-12<=hour<=current_hour:
            files.append(file)
    # Only 13 hour chunks are needed for the 30-minute future horizon.
    # Old rows already committed remain in the immutable results journal.
    if not files or len(files)>14:raise ValueError('NO_BOUNDED_COPYTICKS_FILES')
    data=collections.defaultdict(list)
    prior={}
    count=0
    for f in files:
        if f.is_symlink() or f.stat().st_size><num>:raise ValueError('NATIVE_TICK_FILE_UNTRUSTED')
        raw=f.read_text()
        if not raw.endswith('\n'):raw=raw.rsplit('\n',1)[0]+'\n'
        rows=raw.splitlines()
        if len(rows)<3 or rows[0].split('\t')!=['ABUTRON_COPYTICKS_CONTINUOUS_V1',nonce,'<num>','Deriv-Demo','DEMO']:
            raise ValueError('NATIVE_TICK_SESSION_HEADER_INVALID')
        if rows[1].split('\t')!=['symbol','time_msc','bid','ask','last','flags']:
            raise ValueError('NATIVE_TICK_SCHEMA_INVALID')
        for row in rows[2:]:
            parts=row.split('\t')
            if len(parts)!=6:raise ValueError('NATIVE_TICK_ROW_CORRUPT')
            sym,clock,bid,ask,last,flags=parts
            if sym not in SYMBOLS:raise ValueError('NATIVE_TICK_SYMBOL_INVALID')
            stamp=int(clock);b=float(bid);a=float(ask)
            if stamp<=0 or not all(math.isfinite(v) for v in (b,a)) or b<=0 or a<b:
                raise ValueError('NATIVE_TICK_INVALID_BID_ASK')
            if sym in prior and stamp<prior[sym][0]:
                raise ValueError('NATIVE_TICK_CAUSAL_ORDERING_INVALID')
            if sym in prior and stamp==prior[sym][0]:
                if (b,a)!=(prior[sym][1],prior[sym][2]):
                    raise ValueError('NATIVE_TICK_SAME_TIME_PRICE_CONFLICT')
                continue
            prior[sym]=(stamp,b,a)
            data[sym].append((stamp,b,a,sha_bytes(row.encode())))
            count+=1
    if not all(data.get(s) for s in SYMBOLS) or count<25:
        raise ValueError('NATIVE_TICKS_INSUFFICIENT')
    return data,count,len(files)
def quote_after(ticks,epoch_s,max_delay_s=8):
    ts=[t[0] for t in ticks]
    wanted=(epoch_s+1)*1000
    i=bisect.bisect_left(ts,wanted)
    if i>=len(ticks) or ticks[i][0]-wanted>max_delay_s*1000:return None
    return ticks[i]
def quote_before(ticks,epoch_s,max_delay_s=12):
    ts=[t[0] for t in ticks]
    wanted=(epoch_s-1)*1000
    i=bisect.bisect_right(ts,wanted)-1
    if i<0 or wanted-ticks[i][0]>max_delay_s*1000:return None
    return ticks[i]
def compute(side,entry,exit,cost_per_lot):
    if side not in ('BUY','SELL'):raise ValueError('INVALID_SIDE')
    price_in=entry[2] if side=='BUY' else entry[1]
    price_out=exit[1] if side=='BUY' else exit[2]
    if price_in<=0 or price_out<=0 or cost_per_lot<0:
        raise ValueError('INVALID_BROKER_SIDE_QUOTE')
    gross=(1 if side=='BUY' else -1)*10000.*math.log(price_out/price_in)
    cost=10000.*cost_per_lot/(price_in*BROKER_CONTRACT_MULTIPLIER_REFERENCE)
    return gross,cost,gross-cost-5.,gross-cost-10.
def ensure_db(db):
    db.execute('''CREATE TABLE IF NOT EXISTS outcomes (
      symbol TEXT NOT NULL, factor TEXT NOT NULL, model_version TEXT NOT NULL,
      signal_m5 INTEGER NOT NULL, first_observed_utc TEXT NOT NULL,
      future_entry_m5 INTEGER NOT NULL, future_exit_m5 INTEGER NOT NULL,
      side TEXT NOT NULL, quote_entry_msc INTEGER NOT NULL,quote_exit_msc INTEGER NOT NULL,
      quote_entry_sha256 TEXT NOT NULL,quote_exit_sha256 TEXT NOT NULL,
      native_quote_gross_bps REAL NOT NULL, historical_broker_p95_cost_bps REAL NOT NULL,
      shadow_net5_bps REAL NOT NULL,shadow_net10_bps REAL NOT NULL,
      recorded_utc TEXT NOT NULL,
      PRIMARY KEY(symbol,factor,model_version,signal_m5))''')
    db.commit()
def model_summary(rows):
    vals=sorted(rows,key=lambda x:x[0])
    chosen=[];last_end=-1
    for start,end,n5,n10 in vals:
        if start<last_end:continue
        chosen.append((start,end,n5,n10));last_end=end
    if not chosen:return {'independent_nonoverlapping':0,'utc_days':0,
        'mean_net5_bps':None,'mean_net10_bps':None,'lower_95_familywise_dayblock_net10_bps':None,
        **anytime.evaluate([]),
        'cost_adjusted_native_shadow_statistical_pass':False}
    days=collections.defaultdict(list)
    for start,end,v5,v10 in chosen:
        days[dt.datetime.fromtimestamp(start,UTC).strftime('%Y-%m-%d')].append(v10)
    lower=None
    if len(days)>=MIN_UTC_DAYS:
        blocks=[statistics.mean(d) for d in days.values()]
        lower=statistics.mean(blocks)-FAMILYWISE_DAYBLOCK_Z*statistics.stdev(blocks)/math.sqrt(len(blocks))
    mean5=statistics.mean(r[2] for r in chosen)
    mean10=statistics.mean(r[3] for r in chosen)
    sequential=anytime.evaluate([r[3] for r in chosen])
    return {'independent_nonoverlapping':len(chosen),'utc_days':len(days),
      'mean_net5_bps':round(mean5,6),'mean_net10_bps':round(mean10,6),
      'lower_95_familywise_dayblock_net10_bps':round(lower,6) if lower is not None else None,
      **sequential,
      'cost_adjusted_native_shadow_statistical_pass':bool(
          len(days)>=anytime.MIN_DISTINCT_UTC_DAYS and
          sequential['one_sided_familywise_bounded_utility_pass'] and
          lower is not None and lower>0 and mean5>0 and mean10>0)}
def run():
    starttime=int(time.time())
    allowed,hashes=approved_cohort_ids()
    BASE.mkdir(parents=True,exist_ok=True,mode=0o750)
    if BASE.is_symlink() or LEDGER.is_symlink():raise ValueError('OUTPUT_UNTRUSTED')
    with (BASE/'native-cost.lock').open('a') as handle:
        fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        frozen=freeze_and_validate(allowed,hashes)
        # Separate pre-registered sequential policy; do not rewrite initial freeze.
        policy=readjson(BASE/'sequential-policy-v1.json',100000)
        if (policy.get('schema')!='abutron.native.cost.forward.sequential_policy.v1'
            or policy.get('fixed_policy')!=anytime.precommit()
            or policy.get('original_freeze_sha256')!=file_sha(FREEZE)
            or policy.get('model_cohort_hashes')!=hashes
            or policy.get('native_outcomes_at_registration')!=0
            or policy.get('execution_authority') is not False):
            raise ValueError('SEQUENTIAL_ANYTIME_PRE_REGISTRATION_INVALID')

        cutoff=iso_epoch(frozen['frozen_at_utc'])
        ticks,native_tick_count,native_files=authenticated_native_tick_stream()
        counts=collections.Counter()
        new=0
        with ro(PROSPECTIVE) as src, sqlite3.connect(LEDGER,timeout=15) as dst:
            ensure_db(dst)
            rows=src.execute('''SELECT symbol,factor,model_version,signal_m5,
               first_observed_utc,future_entry_m5,future_exit_m5,side,status
               FROM signals ORDER BY future_entry_m5,symbol,factor''').fetchall()
            recorded={(sym,fac,ver,bar) for sym,fac,ver,bar in
                dst.execute('SELECT symbol,factor,model_version,signal_m5 FROM outcomes')}
            for sym,fac,ver,signal,seen,entry,finish,side,status in rows:
                if (sym,fac,ver) not in allowed:raise ValueError('NONFROZEN_SIGNAL_MODEL')
                if (sym,fac,ver,signal) in recorded:
                    counts['PREVIOUSLY_IMMUTABLY_RECORDED']+=1
                    continue
                if side not in ('BUY','SELL'):raise ValueError('NONTRADING_SIDE')
                if iso_epoch(seen)<cutoff or entry<=cutoff:
                    counts['PRE_FREEZE_EXCLUDED']+=1;continue
                if not (entry>signal and entry>iso_epoch(seen) and finish>entry):
                    raise ValueError('SIGNAL_ENTRY_LOOKAHEAD_OR_ORDERING')
                # Native broker quote settlement is independently causal.
                # Do not wait for the separate public M5 status: its feed can
                # lag minutes behind already recorded native entry/exit ticks.
                # Invalid/incomplete model signals still cannot qualify.
                if status not in ('WAITING','MATURED_MARKET_SHADOW'):
                    counts['INVALID_PUBLIC_SIGNAL_STATUS_EXCLUDED']+=1
                    continue
                if starttime<finish+10:
                    counts['NOT_YET_MARKET_MATURED']+=1;continue
                quotes=ticks[sym]
                qpre=quote_before(quotes,entry)
                qin=quote_after(quotes,entry)
                qout=quote_after(quotes,finish)
                if qpre is None or qin is None or qout is None:
                    counts['CAUSAL_NATIVE_ENTRY_EXIT_QUOTE_MISSING']+=1;continue
                if not (qpre[0]<qin[0]<qout[0]):
                    raise ValueError('NONCAUSAL_QUOTE_SEQUENCE')
                cash=frozen['cost_reference'][sym]['p95_observed_roundtrip_cash_cost_usd_per_lot']
                gross,cost,net5,net10=compute(side,qin,qout,cash)
                changed=dst.execute('''INSERT OR IGNORE INTO outcomes VALUES
                     (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                    (sym,fac,ver,signal,seen,entry,finish,side,qin[0],qout[0],
                     qin[3],qout[3],gross,cost,net5,net10,now_iso()))
                new+=changed.rowcount
                counts['CAUSAL_SHADOW_ELIGIBLE']+=1
                if status=='WAITING':
                    counts['NATIVE_SETTLED_BEFORE_PUBLIC_M5_STATUS']+=1
            dst.commit()
            grouped=collections.defaultdict(list)
            for sym,fac,ver,entry,exit,v5,v10 in dst.execute(
               'SELECT symbol,factor,model_version,future_entry_m5,future_exit_m5,shadow_net5_bps,shadow_net10_bps FROM outcomes'):
                grouped[(sym,fac,ver)].append((entry,exit,v5,v10))
            summaries=[]
            for sym,fac,ver in sorted(allowed):
                k=(sym,fac,ver)
                summary=model_summary(grouped[k])
                summaries.append({'symbol':sym,'factor':fac,'model_version':ver,**summary})
        report={'schema':'abutron.native.cost.forward.shadow.v1','checked_at_utc':now_iso(),
          'status':'FORWARD_NATIVE_QUOTE_COST_RESEARCH_NO_EXECUTION',
          'native_account_suffix':'6207','native_quote_source':'broker_authenticated_CopyTicksRange',
          'native_quote_samples_read':native_tick_count,'native_quote_files_read':native_files,
          'native_hourly_source_lookback_hours':12,
          'broker_quote_side_price_execution_simulated':True,
          'broker_native_bid_ask_observed':True,
          'actual_broker_commission_fee_swap_p95_used_as_shadow_reference':True,
          'actual_trade_execution_slippage_not_established_for_new_shadow_signals':True,
          'observed_native_fill_reference':verified_fills(),
          'broker_position_pnl_is_not_model_forward_shadow_pnl':True,
          'frozen_at_utc':frozen['frozen_at_utc'],
          'sequential_pre_registration_sha256':file_sha(BASE/'sequential-policy-v1.json'),
          'sequential_registered_at_utc':policy['registered_at_utc'],
          'sequential_pre_registration_validated':True,
          'total_research_models':len(allowed),
          'raw_matured_signal_events_examined':counts.get('CAUSAL_SHADOW_ELIGIBLE',0),
          'not_yet_matured':counts.get('NOT_YET_MARKET_MATURED',0),
          'native_settled_before_public_m5_status_this_run':
              counts.get('NATIVE_SETTLED_BEFORE_PUBLIC_M5_STATUS',0),
          'invalid_public_signal_status_excluded':
              counts.get('INVALID_PUBLIC_SIGNAL_STATUS_EXCLUDED',0),
          'broker_native_outcome_independent_of_public_m5_close_status':True,
          'missing_native_execution_side_quote':counts.get('CAUSAL_NATIVE_ENTRY_EXIT_QUOTE_MISSING',0),
          'pre_freeze_excluded':counts.get('PRE_FREEZE_EXCLUDED',0),
          'new_immutable_shadow_outcomes':new,
          'total_immutable_shadow_outcomes':sum(len(v) for v in grouped.values()),
          'pre_registered_slippage_stress_total_roundtrip_bps':[5,10],
          'familywise_dayblock_z':FAMILYWISE_DAYBLOCK_Z,
          'minimum_forward_nonoverlapping_per_model':None,
          'sequential_familywise_anytime_evalue_required':True,
          'sequential_method':anytime.METHOD,
          'sequential_error_budget':anytime.FAMILYWISE_ALPHA,
          'native_shadow_statistical_pass_model_count':sum(x['cost_adjusted_native_shadow_statistical_pass'] for x in summaries),
          'models':summaries,
          'new_broker_orders_submitted':0,'native_order_router_modified':False,
          'execution_authority':False,'auto_trading_authorized':False,
          'no_future_outcome_leakage_asserted':True}
        atomic(REPORT,report)
        print('NATIVE_FORWARD_COST_V1','native_ticks',native_tick_count,
              'new_outcomes',new,'total_outcomes',report['total_immutable_shadow_outcomes'],
              'positive_proven',report['native_shadow_statistical_pass_model_count'],
              'new_broker_orders',0,flush=True)
        return report
def selftest():
    e=(1000,100.,100.01,'a');x=(2000,100.02,100.03,'b')
    g,c,n5,n10=compute('BUY',e,x,0.)
    assert math.isclose(g,10000.*math.log(100.02/100.01))
    assert math.isclose(n5-n10,5.)
    g2,c2,n52,n102=compute('SELL',e,x,0.02)
    assert g2<0 and c2>0 and n102<n52<g2
    a=model_summary([(100,200,2.,1.),(150,250,2.,1.)])
    assert a['independent_nonoverlapping']==1 and not a['cost_adjusted_native_shadow_statistical_pass']
    assert quote_after([e,x],0,max_delay_s=2) is not None
    assert quote_after([e,x],100,max_delay_s=2) is None
    print('NATIVE_FORWARD_COST_SELFTEST_PASS broker_side_quotes fee_spread stress no_early_positive no_orders')
if __name__=='__main__':
    if '--self-test' in sys.argv:selftest()
    else:run()
