#!/usr/bin/env python3
"""Isolated customer-by-customer APEX SMC research. No order or control APIs."""
from __future__ import annotations
import datetime as dt
import hashlib
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path[:0] = ['/opt/apex-smc-shadow-v1', '/opt/apex-client-mt5', '/opt/apex/runtime']
from smc_shadow import assess, SCHEMA
import native_apex_feed as feed

ROOT = Path('/var/lib/apex-smc-shadow')
SOURCE_DB = 'file:/var/lib/apex-signup/accounts.sqlite3?mode=ro'
DEST = ROOT / 'observations.sqlite3'

def hash_id(value: str) -> str:
    return hashlib.sha256(value.encode('ascii')).hexdigest()[:24]

def read_accounts():
    with sqlite3.connect(SOURCE_DB, uri=True, timeout=5) as conn:
        conn.execute('PRAGMA query_only=ON')
        rows = conn.execute(
            "SELECT id,account_id,broker,environment,broker_server,account_reference,"
            "worker_binding,status FROM apex_mt5_connections "
            "WHERE broker='Deriv' AND environment='DEMO' AND status='CONNECTED' ORDER BY id"
        ).fetchall()
    return rows

def run():
    if os.geteuid() != 0:
        raise RuntimeError('ROOT_ONLY_BROKER_FEED_READ')
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    ROOT.chmod(0o700)
    statuses = []
    # Validate each broker identity and all 78 account-bound histories separately.
    batch = []
    for cid,owner,broker,environment,server,login,worker,status in read_accounts():
        opaque = hash_id(cid)
        try:
            if not (len(cid) == 32 and all(c in '0123456789abcdef' for c in cid)
                    and worker == 'abutron-client-mt5-' + cid
                    and server == 'Deriv-Demo'
                    and feed.private_manager.attest(cid, broker, server)):
                raise ValueError('ACCOUNT_BOUND_BROKER_PROOF_UNVERIFIED')
            home = Path('/var/lib/private') / worker
            health = json.loads((home/'worker-health.json').read_text())
            nonce = health['nonce']
            if not (len(nonce) == 32 and all(c in '0123456789abcdef' for c in nonce)):
                raise ValueError('INVALID_NATIVE_NONCE')
            folder = home/'terminal/MQL5/Files'
            acct = feed.account_file(folder/('ABUTRON_NATIVE_ACCOUNT_V2_'+nonce+'.txt'),nonce,login)
            if not acct['all_positions_protected']:
                raise ValueError('UNPROTECTED_ACCOUNT_SKIP_RESEARCH')
            market = feed.bars_file(folder/('ABUTRON_NATIVE_BARS_V2_'+nonce+'.txt'),nonce)
            baseline = feed.scan(market)
            result = assess(market, baseline, enforce_freshness=True)
            if result['schema'] != SCHEMA or result['execution_authorized'] is not False or result['orders_enabled'] is not False:
                raise ValueError('RESEARCH_ENGINE_AUTHORITY_VIOLATION')
            for record in result['instruments']:
                if record['execution_authorized'] is not False or record['orders_enabled'] is not False:
                    raise ValueError('INSTRUMENT_ORDER_AUTHORIZATION_VIOLATION')
                batch.append((opaque,record['symbol'],record['baseline_m5_time'],
                              record['apex_proposal'],record['status'],
                              int(record.get('score',0)),json.dumps(record.get('reasons',[]),separators=(',',':')),
                              result['generated_at_utc']))
            statuses.append({'account':opaque,'status':'VALIDATED','symbols':len(result['instruments']),
                             'research_confirmed':sum(r['status']=='RESEARCH_CONFIRMED' for r in result['instruments']),
                             'base_buy_sell':sum(r['apex_proposal'] in ('BUY','SELL') for r in result['instruments'])})
        except (ValueError, OSError, KeyError, IndexError, TypeError, UnicodeError, sqlite3.Error, RuntimeError) as err:
            statuses.append({'account':opaque,'status':'SKIPPED','reason':type(err).__name__+':'+str(err)[:90]})
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    with sqlite3.connect(str(DEST), timeout=10) as db:
        db.execute('PRAGMA busy_timeout=10000')
        db.execute("""CREATE TABLE IF NOT EXISTS observations (
            account_hash TEXT NOT NULL, symbol TEXT NOT NULL, m5_close INTEGER NOT NULL,
            baseline TEXT NOT NULL, smc_status TEXT NOT NULL, score INTEGER NOT NULL,
            reasons TEXT NOT NULL, observed_at_utc TEXT NOT NULL,
            PRIMARY KEY(account_hash, symbol, m5_close)
        )""")
        db.execute('CREATE INDEX IF NOT EXISTS idx_observed_at ON observations(observed_at_utc)')
        db.executemany(
            'INSERT OR IGNORE INTO observations(account_hash,symbol,m5_close,baseline,smc_status,score,reasons,observed_at_utc) VALUES(?,?,?,?,?,?,?,?)',
            batch
        )
        db.commit()
        count=db.execute('SELECT COUNT(*) FROM observations').fetchone()[0]
        unique_accounts=db.execute('SELECT COUNT(DISTINCT account_hash) FROM observations').fetchone()[0]
    os.chmod(DEST,0o600)
    # No data crosses into the operator, client-portal or order queues.
    print(json.dumps({'schema':'abutron.apex.smc.shadow_monitor.v1','at_utc':now,
         'status':'RESEARCH_ONLY','orders_sent':0,'trade_execution_authorized':False,
         'accounts':statuses,'frames_per_account':78,'rows_this_cycle':len(batch),
         'stored_observation_rows':count,'stored_accounts':unique_accounts},separators=(',',':')))

if __name__ == '__main__':
    run()
