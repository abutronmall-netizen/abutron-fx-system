#!/usr/bin/python3
"""Research only: completed-candle directional outcomes for independent SMC events.

No order APIs, no MT5 writes, no production trader integration, no broker
credential access. Future bars must exist and be complete. Paper outcome only.
"""
from __future__ import annotations
import datetime as dt
import json
import math
import os
import sqlite3
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.dont_write_bytecode=True
sys.path.insert(0,'/opt/apex-smc-shadow-v1')
from smc_shadow import SYMBOLS, validate_bars

MARKET = Path('/var/lib/apex/operator-live/native-market.json')
OBSERVATIONS = 'file:/var/lib/apex-smc-shadow/observations.sqlite3?mode=ro'
OUTCOME_DB = Path('/var/lib/apex-smc-shadow/forward_outcomes.sqlite3')
HORIZONS = (3,6)  # completed M5 bars: 15 min and 30 min
ACCEPTED = ('RESEARCH_CONFIRMED','RESEARCH_REJECTED')

def normalize_events(raw):
    """No cross-account double count; discard conflicting decisions."""
    by_key=defaultdict(set)
    accounts=defaultdict(set)
    for sym,t,side,status,account in raw:
        if sym not in SYMBOLS or type(t) is not int or side not in ('BUY','SELL') or status not in ACCEPTED:
            continue
        k=(sym,t,side)
        by_key[k].add(status)
        accounts[k].add(account)
    distinct=[]
    conflicted=0
    for k,decisions in sorted(by_key.items()):
        if len(decisions)!=1:
            conflicted+=1
            continue
        distinct.append((*k,next(iter(decisions)),len(accounts[k])))
    return distinct,conflicted

def forward_proxy(bars,signal_open:int,side:str,horizon:int,now:int):
    """Enter hypothetically at next bar OPEN, exit at horizon bar CLOSE.

    Independent OHLC-only price-direction proxy, never a trade P/L or a
    proof of executable stop/spread/fees. Does not read future unclosed bars.
    """
    if side not in ('BUY','SELL') or horizon not in HORIZONS:
        raise ValueError('UNSUPPORTED_SIGNAL_OR_HORIZON')
    if type(signal_open) is not int or type(now) is not int:
        raise ValueError('INVALID_TIMESTAMPS')
    if signal_open + 300*(horizon+1) > now:
        return None
    mapped={x['time']:x for x in bars}
    # Entry at next M5 open and exit at the last of h consecutive
    # completed future M5 bars (no gap-filling/interpolating).
    seq=[mapped.get(signal_open+300*k) for k in range(1,horizon+1)]
    if any(bar is None for bar in seq):
        return None
    entry=float(seq[0]['open'])
    exit_=float(seq[-1]['close'])
    if not (math.isfinite(entry) and math.isfinite(exit_) and entry>0 and exit_>0):
        raise ValueError('INVALID_MARKET_PRICE')
    direction=1 if side=='BUY' else -1
    bp=(exit_/entry-1)*10000*direction
    return {'entry_bar_open_utc':signal_open+300,'entry_price':entry,
            'exit_bar_open_utc':signal_open+300*horizon,
            'exit_price':exit_,'directional_bps':round(bp,6),
            'direction_correct':int(bp>0)}

def collect(market,raw,now):
    if (market.get('schema')!='apex.mt5.market.v1'
        or market.get('source')!='Deriv DEMO MT5'
        or market.get('execution_enabled') is not False
        or set(market.get('data',{}))!=set(SYMBOLS)):
        raise ValueError('INVALID_RESEARCH_ONLY_MARKET_SOURCE')
    published=dt.datetime.fromisoformat(market['generated_at_utc'].replace('Z','+00:00'))
    if published.tzinfo is None or not -15 <= now-published.timestamp() <= 180:
        raise ValueError('STALE_OR_FUTURE_BROKER_MARKET')
    normalized,conflicts=normalize_events(raw)
    results=[]
    pending=0
    for sym,t,side,status,account_count in normalized:
        bars=market['data'][sym]['M5']
        validate_bars(bars,'M5',now=now,enforce_freshness=True)
        # Require the original signal candle itself to exist and be closed.
        mapped={x['time']:x for x in bars}
        if t not in mapped or t+300>now:
            pending+=len(HORIZONS)
            continue
        for h in HORIZONS:
            result=forward_proxy(bars,t,side,h,int(now))
            if result is None:
                pending+=1
                continue
            results.append((sym,t,side,status,h,account_count,result))
    return results,{'distinct_events':len(normalized),'conflicting_events_skipped':conflicts,
                    'unavailable_or_pending_horizons':pending}

def run():
    if os.geteuid()!=0:
        raise RuntimeError('ROOT_ONLY_RESEARCH_INPUT')
    market=json.loads(MARKET.read_text())
    with sqlite3.connect(OBSERVATIONS,uri=True,timeout=7) as c:
        c.execute('PRAGMA query_only=ON')
        raw=c.execute("""SELECT symbol,m5_close,baseline,smc_status,account_hash
                         FROM observations WHERE baseline IN ('BUY','SELL')
                           AND smc_status IN ('RESEARCH_CONFIRMED','RESEARCH_REJECTED')""").fetchall()
    now=int(time.time())
    calculated,stats=collect(market,raw,now)
    OUTCOME_DB.parent.mkdir(mode=0o700,exist_ok=True)
    with sqlite3.connect(str(OUTCOME_DB),timeout=10) as db:
        db.execute('PRAGMA busy_timeout=10000')
        db.execute("""CREATE TABLE IF NOT EXISTS outcomes(
          symbol TEXT NOT NULL,signal_m5_open INTEGER NOT NULL,side TEXT NOT NULL,
          smc_status TEXT NOT NULL,horizon_m5_bars INTEGER NOT NULL,
          observed_account_count INTEGER NOT NULL,
          hypothetical_entry_open REAL NOT NULL,hypothetical_exit_close REAL NOT NULL,
          directional_bps REAL NOT NULL,direction_correct INTEGER NOT NULL,
          market_snapshot_utc TEXT NOT NULL,recorded_utc TEXT NOT NULL,
          PRIMARY KEY(symbol,signal_m5_open,side,horizon_m5_bars)
        )""")
        for sym,t,side,status,h,accounts,result in calculated:
            # Store first complete outcome only; never silently rewrite a
            # historical outcome if later market data revisions occur.
            db.execute("""INSERT OR IGNORE INTO outcomes VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
              (sym,t,side,status,h,accounts,result['entry_price'],result['exit_price'],
               result['directional_bps'],result['direction_correct'],
               market['generated_at_utc'],dt.datetime.now(dt.timezone.utc).isoformat()))
        db.commit()
        count=db.execute('SELECT COUNT(*) FROM outcomes').fetchone()[0]
        summary=db.execute("""SELECT smc_status,horizon_m5_bars,COUNT(*),SUM(direction_correct),
                                     ROUND(AVG(directional_bps),4)
                              FROM outcomes GROUP BY smc_status,horizon_m5_bars
                              ORDER BY horizon_m5_bars,smc_status""").fetchall()
        integrity=db.execute('PRAGMA quick_check').fetchone()[0]
    os.chmod(OUTCOME_DB,0o600)
    report={'schema':'abutron.apex.smc.completed_m5_outcomes.v1',
            'research_only':True,'orders_submitted':0,'broker_stop_feasibility_verified':False,
            'price_direction_proxy_only':True,'fee_slippage_spread_included':False,
            'outcome_count':count,'groups':summary,'sqlite_integrity':integrity,**stats}
    print(json.dumps(report,sort_keys=True,separators=(',',':')))

if __name__=='__main__':
    run()
