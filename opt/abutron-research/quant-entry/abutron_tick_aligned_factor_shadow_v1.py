#!/usr/bin/env python3
"""ABUTRON isolated causal tick-aligned signal research: NO order authority.

Only public Deriv quote prices are current. Historical authenticated MT5 spread
p95 and deal commissions are calibration references, not executable quotes or
proof of live request-to-fill slippage. All new filter results start strictly
AFTER a permanently frozen cohort timestamp.
"""
from __future__ import annotations
import datetime as dt
import fcntl
import hashlib
import json
import math
import os
import sqlite3
import statistics
import tempfile
import time
from collections import defaultdict
from pathlib import Path

UTC = dt.timezone.utc
ROOT = Path('/var/lib/abutron-tick-factor-shadow')
LEDGER = ROOT / 'prospective-tick-aligned.sqlite3'
FROZEN = ROOT / 'frozen-research-cohort-v1.json'
REPORT = ROOT / 'latest.json'
PUB_DB = Path('/var/lib/abutron-public-spot-research/public-spot.sqlite3')
PUB_REPORT = Path('/var/lib/abutron-public-spot-research/latest-report.json')
CALIB = Path('/opt/abutron-research/tick-intelligence/public_spot_calibration_v1.json')
COHORT_ROOT = Path('/var/lib/abutron-quant-first/rdagent-qwen-discovery')
COHORTS = (COHORT_ROOT / 'frozen-cohort-v1.json', COHORT_ROOT / 'expression-frozen-cohort-v1.json')
PROSPECTIVE = COHORT_ROOT / 'prospective.sqlite3'
HYPOTHESES = ('all_frozen_signals', 'tick_30s_momentum_agrees', 'tick_30s_momentum_disagrees', 'tick_30s_not_overextended_12bps')
SYMBOLS = ('R_10', 'R_25', 'R_50', 'R_75', 'R_100')


def utc(epoch):
    return dt.datetime.fromtimestamp(epoch, UTC).isoformat()


def checked_json(path, maxsize=200000):
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= maxsize:
        raise ValueError('RESEARCH_SOURCE_INVALID ' + str(path))
    return json.loads(path.read_text())


def sha(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError('SOURCE_PATH_UNTRUSTED')
    return hashlib.file_digest(path.open('rb'), 'sha256').hexdigest()


def safe_write(path, obj):
    if path.is_symlink():
        raise ValueError('REPORT_SYMLINK_DENIED')
    fd, temp = tempfile.mkstemp(prefix='.shadow-', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'w') as handle:
            json.dump(obj, handle, sort_keys=True, indent=2, allow_nan=False)
            handle.write('\n')
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp, 0o640)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def read_only_db(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError('SOURCE_DB_UNTRUSTED')
    conn = sqlite3.connect('file:' + str(path) + '?mode=ro', uri=True, timeout=12)
    conn.execute('PRAGMA query_only=ON')
    return conn


def snapshot_public_quotes_db():
    # Public source uses WAL journaling. Never grant research write access to its
    # directory or open the live DB in a way that requires modifying its -shm.
    # Copy only a quiescent, checkpointed snapshot; fail closed on WAL activity.
    import shutil
    source = PUB_DB
    target = ROOT / 'readonly-public-spot-snapshot.sqlite3'
    if source.is_symlink() or not source.is_file() or target.is_symlink():
        raise ValueError('PUBLIC_QUOTE_SOURCE_OR_SNAPSHOT_SYMLINK')
    wal = Path(str(source) + '-wal')
    def state():
        st = source.stat()
        if st.st_size < 1024 or st.st_size > 200_000_000:
            raise ValueError('PUBLIC_SQLITE_SOURCE_SIZE_INVALID')
        if wal.exists() and wal.stat().st_size != 0:
            raise ValueError('PUBLIC_SQLITE_WAL_HAS_UNCHECKPOINTED_WRITES')
        return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    before = state()
    fd,tmp = tempfile.mkstemp(prefix='.public-spot-readonly-copy-',dir=str(ROOT))
    try:
        with source.open('rb') as src, os.fdopen(fd,'wb') as dst:
            shutil.copyfileobj(src,dst,1024*1024)
            dst.flush();os.fsync(dst.fileno())
        if state() != before or os.stat(tmp).st_size != before[2]:
            raise ValueError('PUBLIC_SQLITE_SOURCE_CHANGED_DURING_SNAPSHOT')
        os.chmod(tmp,0o600)
        os.replace(tmp,target)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
    # SQLite never opens the live source: its WAL shared-memory is inaccessible.
    with read_only_db(target) as check:
        if check.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            raise ValueError('PUBLIC_QUOTE_SNAPSHOT_INTEGRITY_FAILED')
    return target


def quote_after(conn, symbol, epoch, slack=3):
    return conn.execute('SELECT epoch,quote FROM public_quotes WHERE symbol=? AND epoch BETWEEN ? AND ? ORDER BY epoch ASC LIMIT 1', (symbol, epoch, epoch + slack)).fetchone()


def quote_before(conn, symbol, epoch, slack=3):
    return conn.execute('SELECT epoch,quote FROM public_quotes WHERE symbol=? AND epoch BETWEEN ? AND ? ORDER BY epoch DESC LIMIT 1', (symbol, epoch - slack, epoch)).fetchone()


def hypotheses(signal_side, thirty_second_return_bps):
    aligned = (1 if signal_side == 'BUY' else -1) * thirty_second_return_bps
    return {
        'all_frozen_signals': True,
        'tick_30s_momentum_agrees': aligned > 0,
        'tick_30s_momentum_disagrees': aligned < 0,
        'tick_30s_not_overextended_12bps': abs(aligned) <= 12,
    }


def estimated_net_bid_to_bid(entry_bid, exit_bid, side, historical_p95_spread_bps, historical_commission_bps, slip_bps):
    if side not in ('BUY','SELL') or min(entry_bid, exit_bid) <= 0:
        raise ValueError('BAD_SIGNAL_PRICE_OR_SIDE')
    if not all(math.isfinite(x) and x >= 0 for x in (historical_p95_spread_bps, historical_commission_bps, slip_bps)):
        raise ValueError('BAD_COST_CALIBRATION')
    sign = 1 if side == 'BUY' else -1
    return sign * 10000 * math.log(exit_bid / entry_bid) - historical_p95_spread_bps - historical_commission_bps - slip_bps


def model_identity_hashes():
    models = {}
    for path in COHORTS:
        obj = checked_json(path, 260000)
        if obj.get('execution_authority', obj.get('new_order_authority')) is not False:
            raise ValueError('COHORT_EXECUTION_BOUNDARY_INVALID')
        for symbol, factors in obj['models'].items():
            for name, params in factors.items():
                key = (symbol, name, params['model_version'])
                if key in models:
                    raise ValueError('COHORT_DUPLICATE_MODEL')
                models[key] = True
    return models, {path.name: sha(path) for path in COHORTS}


def validate_sources(now):
    pub = checked_json(PUB_REPORT, 300000)
    calib = checked_json(CALIB, 30000)
    if pub.get('schema') != 'abutron.deriv.public_spot_storage.v1' or pub.get('status') != 'DERIV_PUBLIC_SPOT_RESEARCH_FEED_ACTIVE':
        raise ValueError('PUBLIC_SOURCE_NOT_VERIFIED')
    if pub.get('public_api_quote_is_not_native_mt5_live_ask_or_executable_bid') is not True:
        raise ValueError('PUBLIC_QUOTE_BASIS_NOT_DISCLOSED')
    if calib.get('schema') != 'abutron.deriv.public_spot_research_calibration.v1' or calib.get('crossvalidated_official_public_deriv_spot_vs_native_mt5') is not True or calib.get('live_ask_available') is not False:
        raise ValueError('NATIVE_SPREAD_AND_BID_CALIBRATION_UNVERIFIED')
    if set(calib.get('symbols', {})) != set(SYMBOLS) or pub.get('calibration_sha256') != sha(CALIB):
        raise ValueError('CALIBRATION_IDENTITY_CONFLICT')
    last = int(pub.get('last_api_quote_epoch', 0))
    checked = dt.datetime.fromisoformat(pub['checked_at_utc'].replace('Z', '+00:00')).timestamp()
    if not 0 <= now - checked <= 420 or not 0 <= now - last <= 420:
        raise ValueError('PUBLIC_PRICE_FEED_STALE')
    models, fingerprints = model_identity_hashes()
    for sym in SYMBOLS:
        x = calib['symbols'][sym]
        if x.get('historical_exact_quote_basis_rate', 0) < .98 or x.get('historical_observed_spread_p95_bps', -1) < 0 or x.get('historical_broker_deal_commission_reference_bps', -1) < 0:
            raise ValueError('NATIVE_BID_OR_COST_REFERENCE_UNVERIFIED')
    return pub, calib, models, fingerprints


def freeze_cohort(now, fingerprints, calibration_hash):
    candidate = {
        'schema':'abutron.quant.tick_aligned_prospective_cohort.v1',
        'frozen_at_utc':utc(now), 'frozen_epoch':now,
        'hypotheses':list(HYPOTHESES),
        'tick_decision_lag_seconds':1,
        'earliest_proxy_entry_after_decision_seconds':1,
        'reference_spread':'ARCHIVED_MT5_NATIVE_P95_NOT_CURRENT_EXECUTABLE',
        'commission':'ARCHIVED_BROKER_DEAL_COST_REFERENCE',
        'slippage_bps_scenarios':[5,10],
        'immutable_model_cohort_sha256':fingerprints,
        'calibration_sha256':calibration_hash,
        'minimum_independent_model_evidence_to_consider_promotion':200,
        'research_only':True,'execution_authority':False,
    }
    if not FROZEN.exists():
        fd=os.open(FROZEN, os.O_CREAT|os.O_EXCL|os.O_WRONLY, 0o640)
        with os.fdopen(fd,'w') as f:
            json.dump(candidate,f,sort_keys=True,indent=2); f.write('\n'); f.flush();os.fsync(f.fileno())
    obj=checked_json(FROZEN,30000)
    for k in ('schema','hypotheses','immutable_model_cohort_sha256','calibration_sha256','research_only','execution_authority'):
        if obj.get(k)!=candidate[k]:
            raise ValueError('FROZEN_RESEARCH_COHORT_CHANGED ' + k)
    if not isinstance(obj.get('frozen_epoch'),int) or obj['frozen_epoch']>now or obj['frozen_epoch']<=0:
        raise ValueError('FROZEN_TIMESTAMP_INVALID')
    return obj


def ledger_schema(c):
    c.execute('''CREATE TABLE IF NOT EXISTS outcomes (
      symbol TEXT NOT NULL, factor TEXT NOT NULL, version TEXT NOT NULL,
      signal_m5 INTEGER NOT NULL, hypothesis TEXT NOT NULL,
      decision_epoch INTEGER NOT NULL, entry_epoch INTEGER NOT NULL, exit_epoch INTEGER NOT NULL,
      net5_bps REAL NOT NULL, net10_bps REAL NOT NULL,
      PRIMARY KEY (symbol,factor,version,signal_m5,hypothesis))''')
    c.execute('CREATE INDEX IF NOT EXISTS outcomes_model ON outcomes(symbol,factor,version,hypothesis)')


def observation(spot, api_symbol, start, finish, side, reference):
    decision=quote_after(spot,api_symbol,start+1)
    if decision is None:return None,'NO_POST_ENTRY_DECISION_TICK'
    # The feature is computed before the simulated fill. The fill is a LATER quote.
    past=quote_before(spot,api_symbol,decision[0]-30)
    future=quote_after(spot,api_symbol,decision[0]+1)
    exit_quote=quote_after(spot,api_symbol,finish+1)
    if past is None or future is None or exit_quote is None:return None,'MISSING_CAUSAL_PUBLIC_QUOTES'
    if not past[0]<decision[0]<future[0]<exit_quote[0] or min(past[1],decision[1],future[1],exit_quote[1])<=0:
        return None,'INVALID_CAUSAL_EVENT_ORDER'
    thirty=10000*math.log(decision[1]/past[1])
    return {'decision':decision[0], 'entry':future[0], 'exit':exit_quote[0],
      'net5':estimated_net_bid_to_bid(future[1],exit_quote[1],side,reference['historical_observed_spread_p95_bps'],reference['historical_broker_deal_commission_reference_bps'],5),
      'net10':estimated_net_bid_to_bid(future[1],exit_quote[1],side,reference['historical_observed_spread_p95_bps'],reference['historical_broker_deal_commission_reference_bps'],10),
      'filters':hypotheses(side,thirty)},None


def run():
    now=int(time.time())
    pub,calib,allowed,cohort_hashes=validate_sources(now)
    ROOT.mkdir(mode=0o750, parents=True, exist_ok=True)
    if ROOT.is_symlink() or LEDGER.is_symlink():raise ValueError('WRITABLE_DESTINATION_SYMLINK')
    with (ROOT/'run.lock').open('a') as handle:
        fcntl.flock(handle,fcntl.LOCK_EX | fcntl.LOCK_NB)
        frozen=freeze_cohort(now,cohort_hashes,sha(CALIB))
        new=0; missing=defaultdict(int); examined=0
        with read_only_db(snapshot_public_quotes_db()) as spot, read_only_db(PROSPECTIVE) as prospective, sqlite3.connect(LEDGER,timeout=15) as led:
            ledger_schema(led)
            rows=prospective.execute("""SELECT symbol,factor,model_version,signal_m5,first_observed_utc,future_entry_m5,future_exit_m5,side
                FROM signals WHERE status='MATURED_MARKET_SHADOW' AND first_observed_utc>=? ORDER BY signal_m5""",(frozen['frozen_at_utc'],)).fetchall()
            by_mt5={calib['symbols'][k]['mt5_symbol']:k for k in SYMBOLS}
            for sym,factor,version,signal_m5,observed,entry,finish,side in rows:
                examined+=1
                if (sym,factor,version) not in allowed or side not in ('BUY','SELL'):
                    raise ValueError('UNFROZEN_MODEL_OR_SIDE_IN_FORWARD_JOURNAL')
                if finish <= entry or entry <= signal_m5 or finish+300 > now:
                    missing['UNSAFE_OR_IMMATURE_FORWARD_EVENT']+=1;continue
                event,reason=observation(spot,by_mt5[sym],entry,finish,side,calib['symbols'][by_mt5[sym]])
                if event is None:missing[reason]+=1;continue
                for variant,take in event['filters'].items():
                    if not take:continue
                    cursor=led.execute('''INSERT OR IGNORE INTO outcomes
                    (symbol,factor,version,signal_m5,hypothesis,decision_epoch,entry_epoch,exit_epoch,net5_bps,net10_bps)
                    VALUES(?,?,?,?,?,?,?,?,?,?)''',(sym,factor,version,signal_m5,variant,event['decision'],event['entry'],event['exit'],event['net5'],event['net10']))
                    new+=cursor.rowcount
            led.commit()
            grouped=defaultdict(list)
            for sym,factor,version,variant,t,en5,en10 in led.execute('SELECT symbol,factor,version,hypothesis,entry_epoch,net5_bps,net10_bps FROM outcomes'):
                grouped[(sym,factor,version,variant)].append((t,en5,en10))
            variants=defaultdict(list)
            for (sym,factor,version,variant),observations in grouped.items():
                variants[variant].extend(observations)
            def summary(values):
                days=defaultdict(list)
                for t,v5,v10 in values:
                    days[utc(t)[:10]].append((v5,v10))
                blocks=[statistics.mean(v[1] for v in day) for day in days.values()]
                return {'observations':len(values),'utc_days':len(days),
                        'mean_net5_proxy_bps':round(statistics.mean(v[1] for v in values),5) if values else None,
                        'mean_net10_proxy_bps':round(statistics.mean(v[2] for v in values),5) if values else None,
                        'day_block_lower_bound_net10_bps':round(statistics.mean(blocks)-3.6*statistics.stdev(blocks)/math.sqrt(len(blocks)),5) if len(blocks)>1 else None}
            report={
                'schema':'abutron.quant.tick_aligned_causal_shadow.v1',
                'checked_at_utc':utc(now),'status':'RESEARCH_ONLY_FORWARD_TICK_ALIGNED_COST_STRESS',
                'freeze_utc':frozen['frozen_at_utc'],
                'model_count':len(allowed),'hypotheses':list(HYPOTHESES),
                'public_price_latest_utc':utc(int(pub['last_api_quote_epoch'])),
                'public_price_age_seconds':now-int(pub['last_api_quote_epoch']),
                'public_quotes_executable_bid_ask':False,
                'historical_native_p95_spread_is_not_live_spread':True,
                'model_specific_verified_slippage_distribution':False,
                'hypothetical_slippage_scenarios_bps':[5,10],
                'native_order_requests_sent':0,'execution_authority':False,
                'client_switches_risk_positions_and_router_modified':False,
                'signals_examined_after_freeze':examined,
                'new_filtered_shadow_records':new,
                'missing_or_ineligible_events':dict(missing),
                'total_shadow_records':sum(len(v) for v in grouped.values()),
                'models_with_at_least_200_distinct_forward_observations':sum(len(v)>=200 for k,v in grouped.items() if k[3]=='all_frozen_signals'),
                'retrospective_models_promoted':0,'prospective_models_promoted':0,
                'variant_summaries_not_independent_broker_trade_returns':{v:summary(variants[v]) for v in HYPOTHESES},
                'model_variant_summaries':{'|'.join(k):summary(v) for k,v in grouped.items()},
                'frozen_research_cohort_sha256':sha(FROZEN),
                'public_spot_calibration_sha256':sha(CALIB),
            }
        safe_write(REPORT,report)
        print('TICK_ALIGNED_CAUSAL_RESEARCH','new',new,'total',report['total_shadow_records'],'models',len(allowed),'orders',0,flush=True)
        return report


def self_test():
    with sqlite3.connect(':memory:') as c:
        c.execute('CREATE TABLE public_quotes(symbol TEXT,epoch INTEGER,quote REAL, PRIMARY KEY(symbol,epoch))')
        for i in range(120):
            c.execute('INSERT INTO public_quotes VALUES(?,?,?)',('R_10',10000+i,100+i*.0001))
        reference={'historical_observed_spread_p95_bps':1.,'historical_broker_deal_commission_reference_bps':2.}
        event,reason=observation(c,'R_10',10035,10085,'BUY',reference)
        assert reason is None and event['decision']<event['entry']<event['exit']
        assert abs(event['net5']-event['net10']-5)<1e-10
        assert event['filters']['tick_30s_momentum_agrees'] and not event['filters']['tick_30s_momentum_disagrees']
        assert observation(c,'R_10',50000,50100,'BUY',reference)[1]=='NO_POST_ENTRY_DECISION_TICK'
        assert estimated_net_bid_to_bid(100,101,'BUY',1,2,5)>0
        assert estimated_net_bid_to_bid(100,101,'SELL',1,2,5)<0
        assert hypotheses('BUY',-1)['tick_30s_momentum_disagrees']
    print('TICK_ALIGNED_CAUSAL_SELFTEST_PASS no_future_signal_feature later_proxy_entry fixed_costs no_orders')


if __name__ == '__main__':
    import sys
    self_test() if '--self-test' in sys.argv else run()
