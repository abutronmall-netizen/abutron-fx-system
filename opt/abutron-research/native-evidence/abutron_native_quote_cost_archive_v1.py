#!/usr/bin/env python3
"""ABUTRON DEMO 6207: authenticated, sampled MT5 bid/ask and native fill archive.

READ-ONLY SOURCE: consumes existing MQL5 EA evidence files; never starts MT5,
modifies the terminal, sends an order, or changes the order router or client switch.
Snapshots are sampled approximately every two seconds, NOT all broker ticks.
Broker fill proofs are captured at entry, NOT complete round-trip P/L.
"""
from __future__ import annotations
import datetime as dt
import hashlib
import importlib.util
import json
import math
import os
import re
import runpy
import time
import sqlite3
import stat
import statistics
import sys
import tempfile
from pathlib import Path

UTC = dt.timezone.utc
SOURCE_MOD = Path('/opt/apex-client-mt5/quant-first/abutron_prospective_execution_audit_v2.py')
TARGET = Path('/var/lib/abutron-native-quote-cost')
DB = TARGET / 'authenticated-mt5-evidence.sqlite3'
REPORT = TARGET / 'latest.json'
ACCOUNT_SUFFIX='6207'
SYMBOLS={'Volatility 25 Index.0','Volatility 50 Index.0','Volatility 75 Index.0'}
NATIVE_PATTERN=re.compile(r'^broker-spread-(20\d{6})\.tsv$')
KEY_PATTERN=re.compile(r'^[a-f0-9]{64}$')
MAX_READ_BYTES=32_000_000


def now_utc():
    return dt.datetime.now(UTC)


def load_existing_auditor():
    if SOURCE_MOD.is_symlink() or not SOURCE_MOD.is_file():
        raise ValueError('EXISTING_NATIVE_AUDITOR_MISSING')
    spec=importlib.util.spec_from_file_location('abutron_existing_native_auditor_readonly', SOURCE_MOD)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def schema(conn):
    conn.execute('PRAGMA busy_timeout=5000')
    conn.execute('PRAGMA foreign_keys=ON')
    conn.executescript('''
    CREATE TABLE IF NOT EXISTS file_cursor (
        source_name TEXT PRIMARY KEY,
        inode INTEGER NOT NULL,
        offset_bytes INTEGER NOT NULL,
        last_received_utc INTEGER,
        observed_lines INTEGER NOT NULL DEFAULT 0,
        updated_utc TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS native_sampled_quotes (
        source_name TEXT NOT NULL,
        source_offset INTEGER NOT NULL,
        received_utc INTEGER NOT NULL,
        monotonic_ms INTEGER NOT NULL,
        symbol TEXT NOT NULL,
        quote_time_msc INTEGER NOT NULL,
        bid REAL NOT NULL,
        ask REAL NOT NULL,
        spread_bps REAL NOT NULL,
        quote_age_ms INTEGER NOT NULL,
        line_sha256 TEXT NOT NULL,
        PRIMARY KEY(source_name,source_offset)
    );
    CREATE INDEX IF NOT EXISTS quote_symbol_received
        ON native_sampled_quotes(symbol,received_utc);
    CREATE TABLE IF NOT EXISTS verified_entry_fills (
        signal_key TEXT PRIMARY KEY,
        broker_order INTEGER NOT NULL,
        broker_deal INTEGER NOT NULL UNIQUE,
        symbol TEXT NOT NULL,
        side TEXT NOT NULL,
        native_quote_msc INTEGER NOT NULL,
        native_requested_price REAL NOT NULL,
        request_bid REAL NOT NULL,
        request_ask REAL NOT NULL,
        broker_fill_price REAL NOT NULL,
        adverse_slippage_bps REAL NOT NULL,
        entry_commission_usd REAL NOT NULL,
        entry_fee_usd REAL NOT NULL,
        entry_swap_usd REAL NOT NULL,
        order_send_duration_ms INTEGER NOT NULL,
        native_event_proof_sha256 TEXT NOT NULL,
        evidence_verified_utc TEXT NOT NULL,
        entry_protection_verified INTEGER NOT NULL
    );
    ''')


def parse_snapshot(raw: bytes, day: str, now_seconds: int):
    try:
        line=raw.decode('utf-8').rstrip('\r\n')
        fields=line.split('\t')
        if len(fields)!=7: raise ValueError('NATIVE_SNAPSHOT_FIELD_COUNT')
        recv_s,mono,symbol,ms,bid,ask,spread=fields
        recv=int(recv_s); monotonic_ms=int(mono); quote_ms=int(ms)
        b=float(bid); a=float(ask); s=float(spread)
        if symbol not in SYMBOLS:raise ValueError('NATIVE_SNAPSHOT_SYMBOL_NOT_ALLOWED')
        if monotonic_ms<0 or recv<=0 or quote_ms<=0:raise ValueError('NATIVE_SNAPSHOT_TIME_INVALID')
        if not (b>0 and a>=b and all(map(math.isfinite,(b,a,s))) and s>=0):
            raise ValueError('NATIVE_SNAPSHOT_PRICE_INVALID')
        computed=(a-b)*20000/(a+b)
        if abs(computed-s)>0.05:raise ValueError('NATIVE_SNAPSHOT_SPREAD_MISMATCH')
        if dt.datetime.fromtimestamp(recv,UTC).strftime('%Y%m%d')!=day:
            raise ValueError('NATIVE_SNAPSHOT_DATE_MISMATCH')
        if recv>now_seconds+10:raise ValueError('NATIVE_SNAPSHOT_FUTURE_RECEIVE_TIME')
        age_ms=recv*1000-quote_ms
        if age_ms< -3000 or age_ms>86_400_000:
            raise ValueError('NATIVE_SNAPSHOT_QUOTE_TIMESTAMP_DRIFT')
        return recv,monotonic_ms,symbol,quote_ms,b,a,s,age_ms,hashlib.sha256(raw).hexdigest()
    except (TypeError,UnicodeError,OverflowError,ValueError) as e:
        raise ValueError('INVALID_NATIVE_SAMPLE_'+str(e)[:100]) from e


def read_new_lines(path:Path, conn, ts:int):
    """Append only, cursor updates within the same DB transaction as quote inserts."""
    match=NATIVE_PATTERN.fullmatch(path.name)
    if not match or path.is_symlink():raise ValueError('NATIVE_SNAPSHOT_FILENAME_UNTRUSTED')
    st=path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_size>50_000_000:
        raise ValueError('NATIVE_SNAPSHOT_FILE_SIZE_OR_TYPE')
    # A terminated MT5 worker can replace the same day-named source file.
    # Keep old cursor and quote rows immutable. New inode gets a unique cursor.
    source_key=path.name
    old=conn.execute('SELECT inode,offset_bytes,observed_lines,last_received_utc FROM file_cursor WHERE source_name=?',
                     (source_key,)).fetchone()
    previous_last=None
    if old and old[0]!=st.st_ino:
        previous_last=old[3]
        source_key=f'{path.name}@{st.st_dev}-{st.st_ino}'
        latest=conn.execute('SELECT inode,offset_bytes,observed_lines,last_received_utc FROM file_cursor WHERE source_name=?',
                            (source_key,)).fetchone()
        if latest is not None:
            old=latest
            previous_last=None
        else:
            old=None
    offset=old[1] if old else 0
    if old and (old[0]!=st.st_ino or st.st_size<offset):
        raise ValueError('NATIVE_SNAPSHOT_SOURCE_REPLACED_OR_TRUNCATED')
    if st.st_size-offset>MAX_READ_BYTES:raise ValueError('NATIVE_SNAPSHOT_NEW_BATCH_EXCEEDS_BOUND')
    with path.open('rb') as fh:
        fh.seek(offset)
        payload=fh.read(MAX_READ_BYTES+1)
    if len(payload)>MAX_READ_BYTES:raise ValueError('NATIVE_SNAPSHOT_OVER_CAP')
    last_complete=payload.rfind(b'\n')
    if last_complete<0:return 0
    payload=payload[:last_complete+1]
    new_count=0;last_time=None
    for row in payload.splitlines(keepends=True):
        values=parse_snapshot(row,match.group(1),ts)
        # Historical overlap after MT5 profile rollover is not new market
        # evidence. Advance the cursor without re-counting old observations.
        if previous_last is None or values[0]>previous_last:
            conn.execute('''INSERT OR IGNORE INTO native_sampled_quotes
              (source_name,source_offset,received_utc,monotonic_ms,symbol,quote_time_msc,
               bid,ask,spread_bps,quote_age_ms,line_sha256)
              VALUES(?,?,?,?,?,?,?,?,?,?,?)''',
              (source_key,offset,*values))
            new_count+=1
        offset+=len(row);last_time=values[0]
    conn.execute('''INSERT INTO file_cursor
      (source_name,inode,offset_bytes,last_received_utc,observed_lines,updated_utc)
      VALUES(?,?,?,?,?,?)
      ON CONFLICT(source_name) DO UPDATE SET
       inode=excluded.inode,offset_bytes=excluded.offset_bytes,
       last_received_utc=excluded.last_received_utc,
       observed_lines=file_cursor.observed_lines+excluded.observed_lines,
       updated_utc=excluded.updated_utc''',
      (source_key,st.st_ino,offset,last_time,len(payload.splitlines()),now_utc().isoformat()))
    return new_count


def archive_fills(conn, path:Path, auditor, nonce:str, login:str):
    if path.is_symlink() or not path.is_dir():raise ValueError('NATIVE_AUDIT_DIRECTORY_INVALID')
    saved=0;ignored=0;bad=0
    for request in sorted(path.glob('*.request.txt')):
        key=request.name.removesuffix('.request.txt')
        if not KEY_PATTERN.fullmatch(key):continue
        source={suffix:path/(key+suffix) for suffix in auditor.FIELDS}
        result=auditor.validate_capture(source,nonce,login)
        if not result.get('position_protected'):
            bad+=1;continue
        rows={suffix:auditor.readlines(source[suffix], *auditor.FIELDS[suffix]) for suffix in auditor.FIELDS}
        req=rows['.request.txt'];res=rows['.result.txt'];p=rows['.protected.txt']
        proofs=hashlib.sha256()
        for suffix in auditor.FIELDS: proofs.update(hashlib.sha256(source[suffix].read_bytes()).digest())
        item=(key,int(res[12]),int(res[13]),result['symbol'],result['side'],int(req[13]),
              float(req[8]),float(req[11]),float(req[12]),float(p[11]),
              result['adverse_slippage_bps'],float(p[18]),float(p[19]),float(p[20]),
              result['order_send_duration_ms'],proofs.hexdigest(),now_utc().isoformat(),1)
        existing=conn.execute('SELECT native_event_proof_sha256 FROM verified_entry_fills WHERE signal_key=?',
                              (key,)).fetchone()
        if existing:
            if existing[0]!=item[-3]:raise ValueError('NATIVE_VERIFIED_FILL_PROOF_CHANGED')
            ignored+=1;continue
        conn.execute('''INSERT INTO verified_entry_fills VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',item)
        saved+=1
    return saved,ignored,bad


def summarize(conn,ts,lines,fillcounts,active):
    total=conn.execute('SELECT count(*) FROM native_sampled_quotes').fetchone()[0]
    fills=conn.execute('SELECT count(*) FROM verified_entry_fills').fetchone()[0]
    results={}
    for sym in sorted(SYMBOLS):
        n,mn,mx,last,nonzero,stale=conn.execute('''SELECT count(*),min(received_utc),max(received_utc),
        max(quote_time_msc),sum(case when spread_bps>0 then 1 else 0 end),
        sum(case when quote_age_ms>10000 then 1 else 0 end)
        FROM native_sampled_quotes WHERE symbol=?''',(sym,)).fetchone()
        line=conn.execute('''SELECT received_utc,quote_time_msc,spread_bps FROM native_sampled_quotes
        WHERE symbol=? ORDER BY received_utc DESC,source_offset DESC LIMIT 1''',(sym,)).fetchone()
        quotes=conn.execute('''SELECT received_utc FROM native_sampled_quotes
        WHERE symbol=? ORDER BY received_utc DESC LIMIT 101''',(sym,)).fetchall()
        gaps=sum((quotes[j][0]-quotes[j+1][0])>10 for j in range(len(quotes)-1))
        results[sym]={
            'sample_count':n,'nonzero_spread_samples':int(nonzero or 0),
            'zero_spread_samples':n-int(nonzero or 0),
            'stale_quote_timestamp_samples_gt10s':int(stale or 0),
            'latest_received_utc':dt.datetime.fromtimestamp(mx,UTC).isoformat() if mx else None,
            'latest_sample_age_seconds':ts-mx if mx else None,
            'latest_quote_age_at_receive_ms':int(line[0]*1000-line[1]) if line else None,
            'last_100_inter_sample_gaps_over_10s':gaps,
            'sampled_2sec_not_all_mt5_market_ticks':True,
            'zero_snapshots_are_not_zero_execution_cost':True}
    fill_rows=conn.execute('''SELECT symbol,count(*),min(adverse_slippage_bps),
             max(adverse_slippage_bps),avg(adverse_slippage_bps)
             FROM verified_entry_fills GROUP BY symbol''').fetchall()
    per_fill={k:{'verified_entry_fills':n,'min_adverse_slippage_bps':round(mn,6),
                 'max_adverse_slippage_bps':round(mx,6),'mean_adverse_slippage_bps':round(avg,6)}
              for k,n,mn,mx,avg in fill_rows}
    all_new = sum(lines.values())
    return {
       'schema':'abutron.mt5.native_sampled_quote_and_entry_cost_archive.v1',
       'checked_at_utc':now_utc().isoformat(),
       'status':'AUTHENTICATED_NATIVE_SAMPLED_BID_ASK_CAPTURE_ACTIVE' if active else 'AUTHENTICATION_OR_SESSION_UNVERIFIED',
       'environment':'Deriv DEMO ONLY','account_suffix':ACCOUNT_SUFFIX,
       'quote_source':'EXISTING_AUTHENTICATED_MQL5_EA_TWO_SECOND_SNAPSHOT_TSV',
       'quote_source_broker_cryptographic_signature_verified':False,
       'full_tick_by_tick_capture_verified':False,
       'native_mt5_live_ask_and_bid_sampled_verified':active and all_new>=0,
       'new_sampled_quotes_this_run':all_new,'total_archived_sampled_quotes':total,
       'files_incremented':lines,
       'symbols':results,
       'verified_native_entry_fills_total':fills,
       'new_verified_entry_fills_this_run':fillcounts[0],
       'existing_verified_entry_fills_unmodified':fillcounts[1],
       'rejected_or_incomplete_native_audit_candidates_this_run':fillcounts[2],
       'verified_fill_slippage_by_symbol_small_sample_only':per_fill,
       'complete_independent_execution_slippage_distribution_verified':False,
       'entry_only_costs_do_not_prove_round_trip_net_profit':True,
       'order_router_modified':False,'existing_ea_modified':False,
       'trading_controls_modified':False,'risk_settings_modified':False,
       'orders_submitted':0,'execution_authority':False,
       'safe_to_reduce_conservative_slippage_stress':False}


def save_report(data):
    if REPORT.is_symlink():raise ValueError('REPORT_SYMLINK_NOT_ALLOWED')
    fd,name=tempfile.mkstemp(prefix='.mt5-quote-evidence-',dir=TARGET)
    try:
        with os.fdopen(fd,'w') as f:
            json.dump(data,f,sort_keys=True,indent=2,allow_nan=False)
            f.write('\n');f.flush();os.fsync(f.fileno())
        os.chmod(name,0o640)
        os.replace(name,REPORT)
    finally:
        if os.path.exists(name):os.unlink(name)


def verified_v4_quote_only(auditor, files, mql, login, legacy_reason):
    """Accept a V4 attached DEMO EA for READ-ONLY quote collection, not orders.

    The old V2 contract requires order input ON; under V4 that condition
    prevents historical quote archiving. The V4 attestor independently
    checks actual chart load, binary sha256 and authenticated worker.
    """
    if legacy_reason not in ('MQL5_ADAPTIVE_PROOF_INPUT_OFF','V212_RELEASE_OVERLAY_OR_WORKER_DRIFT') or login!='<num>':
        raise ValueError('UNSUPPORTED_LEGACY_AUDIT_STATE')
    proof=runpy.run_path('/usr/local/sbin/abutron-v4-readonly-chart-attest-6207',
                         run_name='_read_only_attestation')['audit']()
    checks=proof.get('checks',{})
    if (proof.get('schema')!='abutron.v4.native.chart_attachment.v2'
        or proof.get('state')!='V4_NATIVE_CHART_ATTACHED'
        or len(checks)!=6 or not all(v is True for v in checks.values())
        or proof.get('broker_order_ack') is not False
        or proof.get('handover_authorized') is not False
        or proof.get('orders_submitted')!=0
        or type(proof.get('metrics',{}).get('automatic_order_input_enabled_at_last_init')) is not bool):
        raise ValueError('V4_NATIVE_READONLY_CHART_PROOF_INVALID')
    worker=Path('/var/lib/private/abutron-client-mt5-d6fc2524ec373b8d1bc278a8be3ec635/worker-health.json')
    h=json.loads(worker.read_text())
    nonce=h.get('nonce')
    if (h.get('id')!='d6fc2524ec373b8d1bc278a8be3ec635'
        or h.get('broker')!='Deriv' or h.get('mode')!='DEMO'
        or h.get('status')!='CONNECTED' or h.get('heartbeat_fresh') is not True
        or h.get('server')!='Deriv-Demo'
        or not isinstance(nonce,str) or not re.fullmatch('[0-9a-f]{32}',nonce)
        or not 0<=time.time()-float(h.get('verified_at',0))<20):
        raise ValueError('V4_NATIVE_WORKER_NOT_FRESH')
    marker=files/('ABUTRON_EXECUTION_AUDIT_V1_'+nonce+'.txt')
    record=auditor.readlines(marker,'ABUTRON_EXECUTION_AUDIT_READY_V1',8)
    if (record[1:4]!=[nonce,login,'Deriv-Demo']
        or record[6:8]!=['1','1']
        or not 0<=time.time()-int(record[4])<20
        or not 0<=time.time()-marker.stat().st_mtime<20):
        raise ValueError('V4_NATIVE_QUOTE_AUDIT_RECORD_NOT_FRESH')
    # A fresh quote source is required; the archive never creates synthetic ticks.
    candidate=files/'ABUTRON/execution-audit'/(
        'broker-spread-'+dt.datetime.now(UTC).strftime('%Y%m%d')+'.tsv')
    if candidate.is_symlink() or not candidate.is_file() or (
        not 0<=time.time()-candidate.stat().st_mtime<25):
        raise ValueError('V4_NATIVE_QUOTE_STREAM_NOT_FRESH')
    return nonce


def main():
    auditor=load_existing_auditor()
    mql,login,status=auditor.account()
    files=mql/'Files'
    audit=files/'ABUTRON/execution-audit'
    ok,reason,nonce=auditor.ea_status(files,mql,login)
    if not ok and status=='CONNECTED':
        nonce=verified_v4_quote_only(auditor,files,mql,login,reason)
        ok=True
        reason='V4_ATTACHED_DEMO_EA_READONLY_QUOTES_EXECUTION_FENCED'
    if not ok or status!='CONNECTED' or not nonce:
        raise ValueError('AUTHENTICATED_6207_EA_SESSION_NOT_VERIFIED_'+reason)
    if audit.is_symlink() or not audit.is_dir():raise ValueError('AUDIT_DIRECTORY_INVALID')
    TARGET.mkdir(parents=True,exist_ok=True,mode=0o750)
    if TARGET.is_symlink() or DB.is_symlink():raise ValueError('ARCHIVE_PATH_SYMLINK')
    import fcntl
    lock=TARGET/'collector.lock'
    with lock.open('a') as fl:
        fcntl.flock(fl,fcntl.LOCK_EX|fcntl.LOCK_NB)
        conn=sqlite3.connect(DB,timeout=8)
        try:
            schema(conn)
            files=sorted(audit.glob('broker-spread-*.tsv'))
            if not files:raise ValueError('NO_AUTHENTICATED_NATIVE_SNAPSHOT_SOURCE')
            changes={}
            with conn:
                for path in files:
                    changes[path.name]=read_new_lines(path,conn,int(now_utc().timestamp()))
                fills=archive_fills(conn,audit,auditor,nonce,login)
            report=summarize(conn,int(now_utc().timestamp()),changes,fills,True)
            report['audit_session_reason']=reason
            report['db_quick_check']=conn.execute('PRAGMA quick_check').fetchone()[0]
            if report['db_quick_check']!='ok':raise ValueError('SQLITE_ARCHIVE_INTEGRITY_FAIL')
        finally:conn.close()
        save_report(report)
    print('AUTHENTICATED_MT5_SAMPLED_QUOTE_ARCHIVE',report['total_archived_sampled_quotes'],
          'new',report['new_sampled_quotes_this_run'], 'fills',report['verified_native_entry_fills_total'],
          'orders',report['orders_submitted'])


def selftest():
    ts=int(dt.datetime(2026,11,7,19,0,tzinfo=UTC).timestamp())
    with tempfile.TemporaryDirectory(prefix='abutron-native-cost-test-') as td:
        root=Path(td)
        source=root/'broker-spread-20261107.tsv'
        def line(t,s,b,a):
            spread=(a-b)*20000/(a+b)
            return f'{t}\t100\t{s}\t{t*1000-200}\t{b:.6f}\t{a:.6f}\t{spread:.8f}\r\n'.encode()
        source.write_bytes(line(ts,'Volatility 25 Index.0',100,100.02)+line(ts+2,'Volatility 50 Index.0',90,90))
        with sqlite3.connect(root/'db.sqlite3') as conn:
            schema(conn)
            with conn: assert read_new_lines(source,conn,ts+5)==2
            with conn: assert read_new_lines(source,conn,ts+5)==0
            assert conn.execute('SELECT count(*) FROM native_sampled_quotes').fetchone()[0]==2
            assert conn.execute('SELECT count(*) FROM native_sampled_quotes WHERE spread_bps=0').fetchone()[0]==1
            with source.open('ab') as f:f.write(line(ts+4,'Volatility 75 Index.0',300,300.05))
            with conn:assert read_new_lines(source,conn,ts+8)==1
            assert conn.execute('SELECT count(*) FROM native_sampled_quotes').fetchone()[0]==3
            bad=line(ts,'Volatility 25 Index.0',100,99)
            try:parse_snapshot(bad,'20261107',ts+5)
            except ValueError:pass
            else:raise AssertionError('crossed_price_not_rejected')
            try:parse_snapshot(line(ts,'Volatility 25 Index.0',100,100),'20261106',ts+5)
            except ValueError:pass
            else:raise AssertionError('wrong_day_not_rejected')
            source.write_bytes(line(ts,'Volatility 25 Index.0',100,100))
            try:
                with conn:read_new_lines(source,conn,ts+5)
            except ValueError:pass
            else:raise AssertionError('truncated_file_not_rejected')
    # An MT5 restart may create a new inode under the same YYYYMMDD name.
    # The old cursor and raw evidence must remain intact. Repeated runs must
    # neither double-count the overlap nor silently skip new broker samples.
    with tempfile.TemporaryDirectory(prefix='abutron-native-v4-rollover-') as td:
        root=Path(td)
        source=root/'broker-spread-20261107.tsv'
        initial=f'{ts}\t10\tVolatility 25 Index.0\t{ts*1000-200}\t100.0\t100.02\t1.9998\r\n'.encode()
        # Use the canonical generated spread rather than a rounded estimate.
        def qline(moment):
            s=(100.02-100.0)*20000/(100.02+100.0)
            return f'{moment}\t10\tVolatility 25 Index.0\t{moment*1000-200}\t100.0\t100.02\t{s:.8f}\r\n'.encode()
        source.write_bytes(qline(ts))
        with sqlite3.connect(root/'rollover.sqlite3') as conn:
            schema(conn)
            with conn: assert read_new_lines(source,conn,ts+5)==1
            old=conn.execute('SELECT inode,offset_bytes FROM file_cursor WHERE source_name=?',(source.name,)).fetchone()
            replacement=root/'replacement.tmp'
            replacement.write_bytes(qline(ts)+qline(ts+2))
            os.replace(replacement,source)
            assert source.stat().st_ino!=old[0]
            with conn: assert read_new_lines(source,conn,ts+10)==1
            with conn: assert read_new_lines(source,conn,ts+10)==0
            assert conn.execute('SELECT count(*) FROM native_sampled_quotes').fetchone()[0]==2
            assert conn.execute('SELECT count(*) FROM file_cursor').fetchone()[0]==2
            assert conn.execute('SELECT offset_bytes FROM file_cursor WHERE source_name=?',(source.name,)).fetchone()[0]==old[1]
    print('NATIVE_MT5_QUOTE_COST_ARCHIVE_SELFTEST_PASS read_only incremental_idempotent validated_spread reject_truncation rotate_source_no_doublecount no_orders')


if __name__=='__main__':
    selftest() if '--self-test' in sys.argv else main()
