#!/usr/bin/python3
"""APEX AI+SMC/ICT shadow evidence; NO orders, controls, MT5 writes or network."""
from __future__ import annotations
import datetime as dt
import hashlib
import json
import math
import os
import sqlite3
import tempfile
import time
from pathlib import Path

ACCOUNTS=Path('/var/lib/apex-signup/accounts.sqlite3')
LEDGER=Path('/var/lib/apex-client-feed/execution-ledger.sqlite3')
INBOX=Path('/var/lib/apex-client-feed/inboxes')
FEED=Path('/var/lib/apex-client-feed')
SMC=Path('/var/lib/apex-smc-shadow/observations.sqlite3')
OUTCOMES=Path('/var/lib/apex-smc-shadow/forward_outcomes.sqlite3')
AI=Path('/var/lib/abutron-scanner-llm/latest.json')
OUTPUT=Path('/var/lib/apex-ai-smc-evidence')
SYMBOLS=frozenset(['Volatility '+x+' Index.0' for x in ('10','25','50','75','100')] +
                  [a+' '+n+' Index.0' for a in ('Boom','Crash') for n in ('150','300','600','1000')])
SMC_STATES=frozenset(('RESEARCH_CONFIRMED','RESEARCH_REJECTED',
                      'SPIKE_FAMILY_RESEARCH_ONLY','NO_BASE_SIGNAL'))

def read_json(path, limit=3_000_000):
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size>limit:return {}
        data=json.loads(path.read_text(encoding='utf-8'))
        return data if isinstance(data,dict) else {}
    except (OSError,ValueError,UnicodeError):return {}

def ro(path):
    c=sqlite3.connect('file:'+str(path)+'?mode=ro',uri=True,timeout=8)
    c.execute('PRAGMA query_only=ON')
    return c

def utc():return dt.datetime.now(dt.timezone.utc).isoformat()
def opaque(cid):return hashlib.sha256(cid.encode('ascii')).hexdigest()[:24]
def signal_key(owner,cid,sym,bar,side):
    return hashlib.sha256((owner+'|'+cid+'|'+sym+'|M5|'+str(bar)+'|'+side).encode()).hexdigest()
def valid(sym,bar,side,now):
    return sym in SYMBOLS and type(bar) is int and bar>0 and bar%300==0 and bar<=now and side in ('BUY','SELL')

def label(smc,ai):
    if smc=='SPIKE_FAMILY_RESEARCH_ONLY':return 'SPIKE_RESEARCH_ONLY'
    if smc in ('NOT_CAPTURED','NO_BASE_SIGNAL') or ai=='UNREVIEWED':return 'INSUFFICIENT_EVIDENCE'
    if ai=='DISAGREED_OR_HOLD' or smc=='RESEARCH_REJECTED':return 'WOULD_REJECT'
    if smc=='RESEARCH_CONFIRMED' and ai=='AGREED':return 'WOULD_CONFIRM'
    return 'INSUFFICIENT_EVIDENCE'
def exact_ai(report,sym,bar,side):
    if report.get('schema')!='abutron.scanner.llm.v1' or report.get('order_execution_modified') is not False:
        return ('UNREVIEWED',None,None,None)
    reviews=report.get('reviews',[])
    if not isinstance(reviews,list):return ('UNREVIEWED',None,None,None)
    for r in reviews:
        if not isinstance(r,dict) or (r.get('symbol'),r.get('m5_bar_time'),r.get('scanner_proposal'))!=(sym,bar,side):continue
        if r.get('evidence_status')!='MODEL_REVIEW_COMPLETED' or r.get('execution_authorized_by_llm') is not False:continue
        direction=r.get('llm_direction');stamp=r.get('reviewed_at_utc')
        if direction not in ('BUY','SELL','HOLD') or not isinstance(stamp,str):continue
        try:seconds=dt.datetime.fromisoformat(stamp.replace('Z','+00:00')).timestamp()
        except (TypeError,ValueError,OverflowError):continue
        if not bar+300-20<=seconds<=bar+900:continue
        return ('AGREED' if direction==side else 'DISAGREED_OR_HOLD',direction,stamp,r.get('model'))
    return ('UNREVIEWED',None,None,None)

def collect(*,accounts=ACCOUNTS,ledger=LEDGER,smc=SMC,outcomes=OUTCOMES,inbox=INBOX,ai=AI):
    now=int(time.time())
    with ro(accounts) as c:
        rows=c.execute("""SELECT id,account_id,status FROM apex_mt5_connections
          WHERE broker='Deriv' AND environment='DEMO' ORDER BY id""").fetchall()
    ids={cid:(owner,status,opaque(cid)) for cid,owner,status in rows
         if isinstance(cid,str) and len(cid)==32 and isinstance(owner,str) and len(owner)==32}
    by_hash={x[2]:(cid,x[0]) for cid,x in ids.items()}
    events={}
    def event(cid,sym,bar,side):
        if cid not in ids or not valid(sym,bar,side,now):return None
        owner,_,h=ids[cid]
        key=(h,sym,bar,side)
        if key not in events:
            events[key]={'account_hash':h,'symbol':sym,'m5_open':bar,'side':side,
                'signal_key':signal_key(owner,cid,sym,bar,side),'sources':set(),
                'smc':'NOT_CAPTURED','score':None,'reasons':[],
                'ai':'UNREVIEWED','ai_direction':None,'ai_when':None,'ai_model':None,
                'ledger':'NOT_ATTEMPTED','ledger_reason':None,'position':None,
                'outcomes':{}}
        return events[key]
    with ro(smc) as c:
        for h,sym,bar,side,state,score,reasons in c.execute("""SELECT
            account_hash,symbol,m5_close,baseline,smc_status,score,reasons
            FROM observations WHERE baseline IN ('BUY','SELL')"""):
            found=by_hash.get(h)
            if found is None:continue
            e=event(found[0],sym,bar,side)
            if e is None or state not in SMC_STATES:continue
            e['sources'].add('SMC_OBSERVATION')
            e['smc']=state
            e['score']=score if type(score) is int and 0<=score<=100 else None
            try:
                r=json.loads(reasons)
                e['reasons']=[str(x)[:100] for x in r[:12]] if isinstance(r,list) else []
            except (ValueError,TypeError):pass
    with ro(ledger) as c:
        for owner,cid,sym,side,bar,key,state,reason,position in c.execute("""SELECT
            owner,connection_id,symbol,side,m5_bar_time,signal_key,state,reason,broker_position
            FROM attempts WHERE broker='Deriv' AND environment='DEMO'"""):
            if cid not in ids or ids[cid][0]!=owner:continue
            e=event(cid,sym,bar,side)
            if e is None or key!=e['signal_key']:continue
            e['sources'].add('DURABLE_ORDER_LEDGER')
            e['ledger']=str(state)[:60]
            e['ledger_reason']=str(reason)[:120] if reason else None
            e['position']=position if type(position) is int and position>0 else None
    for cid,(owner,status,h) in ids.items():
        doc=read_json(inbox/(cid+'.json'))
        if not (doc.get('schema')=='abutron.apex.customer.signal_inbox.v1' and
                doc.get('account_id')==owner and doc.get('connection_id')==cid and
                doc.get('broker')=='Deriv' and doc.get('environment')=='DEMO' and
                doc.get('orders_submitted')==0 and doc.get('status')=='RESEARCH_PREVIEW'):continue
        candidates=doc.get('candidates',[])
        if not isinstance(candidates,list):continue
        for item in candidates:
            if not isinstance(item,dict) or item.get('execution_authorized') is not False:continue
            sym,side,bar=item.get('symbol'),item.get('side'),item.get('m5_bar_time')
            e=event(cid,sym,bar,side)
            if e is None or item.get('signal_key')!=e['signal_key']:continue
            if not 0<=now-(bar+300)<=420:continue
            e['sources'].add('ACCOUNT_SIGNAL_INBOX')
    report=read_json(ai)
    for e in events.values():
        status,direction,when,model=exact_ai(report,e['symbol'],e['m5_open'],e['side'])
        e.update(ai=status,ai_direction=direction,ai_when=when,ai_model=model)
    market={}
    for e in events.values():
        market.setdefault((e['symbol'],e['m5_open'],e['side']),[]).append(e)
    with ro(outcomes) as c:
        for sym,bar,side,smc_state,horizon,bps,correct in c.execute("""SELECT symbol,
          signal_m5_open,side,smc_status,horizon_m5_bars,directional_bps,direction_correct
          FROM outcomes WHERE horizon_m5_bars IN (3,6)"""):
            if type(horizon) is not int or not isinstance(bps,(int,float)) or not math.isfinite(bps):continue
            for e in market.get((sym,bar,side),()):
                if e['smc']!=smc_state:continue
                e['outcomes'][horizon]=(round(float(bps),6),int(correct))
    return events,ids

def atomic_json(path,data):
    fd,tmp=tempfile.mkstemp(prefix='.evidence-',dir=str(path.parent))
    try:
        with os.fdopen(fd,'w') as f:
            json.dump(data,f,sort_keys=True,allow_nan=False,indent=2)
            f.flush();os.fsync(f.fileno())
        os.chmod(tmp,0o600);os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
def run(*,output=OUTPUT,**inputs):
    if os.geteuid()!=0:raise RuntimeError('ROOT_REQUIRED_NO_BROKER_ACTIONS')
    events,ids=collect(**inputs)
    output=Path(output)
    output.mkdir(parents=True,exist_ok=True,mode=0o700)
    os.chmod(output,0o700)
    database=output/'confirmation.sqlite3'
    now=utc()
    with sqlite3.connect(str(database),timeout=12) as db:
        db.execute('PRAGMA busy_timeout=12000')
        db.execute("""CREATE TABLE IF NOT EXISTS signals(
            account_hash TEXT NOT NULL,symbol TEXT NOT NULL,m5_open INTEGER NOT NULL,
            side TEXT NOT NULL,signal_key TEXT NOT NULL,first_seen_utc TEXT NOT NULL,
            last_seen_utc TEXT NOT NULL,source_flags TEXT NOT NULL,
            smc_status TEXT NOT NULL,smc_score INTEGER,smc_reasons TEXT NOT NULL,
            ai_status TEXT NOT NULL,ai_direction TEXT,ai_reviewed_utc TEXT,ai_model TEXT,
            shadow_decision TEXT NOT NULL,ledger_state TEXT NOT NULL,ledger_reason TEXT,
            broker_position INTEGER,realized_broker_net_pnl_usd REAL,
            broker_costs_verified INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(account_hash,symbol,m5_open,side))""")
        db.execute("""CREATE TABLE IF NOT EXISTS directional_outcomes(
            account_hash TEXT NOT NULL,symbol TEXT NOT NULL,m5_open INTEGER NOT NULL,
            side TEXT NOT NULL,horizon_m5_bars INTEGER NOT NULL,
            directional_bps REAL NOT NULL,direction_correct INTEGER NOT NULL,
            price_direction_only INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY(account_hash,symbol,m5_open,side,horizon_m5_bars))""")
        for key,e in events.items():
            old=db.execute("""SELECT ai_status,ai_direction,ai_reviewed_utc,ai_model,source_flags
                FROM signals WHERE account_hash=? AND symbol=? AND m5_open=? AND side=?""",key).fetchone()
            if old:
                e['sources'].update(x for x in old[4].split(',') if x)
                if e['ai']=='UNREVIEWED' and old[0]!='UNREVIEWED':
                    e.update(ai=old[0],ai_direction=old[1],ai_when=old[2],ai_model=old[3])
            row=(e['account_hash'],e['symbol'],e['m5_open'],e['side'],e['signal_key'],
                 now,now,','.join(sorted(e['sources'])),e['smc'],e['score'],
                 json.dumps(e['reasons']),e['ai'],e['ai_direction'],e['ai_when'],
                 e['ai_model'],label(e['smc'],e['ai']),e['ledger'],e['ledger_reason'],
                 e['position'])
            db.execute("""INSERT INTO signals(account_hash,symbol,m5_open,side,signal_key,
                first_seen_utc,last_seen_utc,source_flags,smc_status,smc_score,
                smc_reasons,ai_status,ai_direction,ai_reviewed_utc,ai_model,
                shadow_decision,ledger_state,ledger_reason,broker_position)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(account_hash,symbol,m5_open,side) DO UPDATE SET
                last_seen_utc=excluded.last_seen_utc,
                source_flags=excluded.source_flags,smc_status=excluded.smc_status,
                smc_score=excluded.smc_score,smc_reasons=excluded.smc_reasons,
                ai_status=excluded.ai_status,ai_direction=excluded.ai_direction,
                ai_reviewed_utc=excluded.ai_reviewed_utc,ai_model=excluded.ai_model,
                shadow_decision=excluded.shadow_decision,
                ledger_state=excluded.ledger_state,ledger_reason=excluded.ledger_reason,
                broker_position=excluded.broker_position""",row)
            for horizon,(bps,correct) in e['outcomes'].items():
                db.execute("""INSERT INTO directional_outcomes
                    (account_hash,symbol,m5_open,side,horizon_m5_bars,directional_bps,direction_correct)
                    VALUES(?,?,?,?,?,?,?)
                    ON CONFLICT(account_hash,symbol,m5_open,side,horizon_m5_bars)
                    DO UPDATE SET directional_bps=excluded.directional_bps,
                    direction_correct=excluded.direction_correct""",(*key,horizon,bps,correct))
        db.commit()
        assert db.execute('PRAGMA quick_check').fetchone()[0]=='ok'
        count=db.execute('SELECT count(*) FROM signals').fetchone()[0]
        distinct=db.execute('SELECT count(*) FROM (SELECT DISTINCT symbol,m5_open,side FROM signals)').fetchone()[0]
        distribution=dict(db.execute('SELECT shadow_decision,count(*) FROM signals GROUP BY shadow_decision'))
        smc_status=dict(db.execute('SELECT smc_status,count(*) FROM signals GROUP BY smc_status'))
        ledger_states=dict(db.execute('SELECT ledger_state,count(*) FROM signals GROUP BY ledger_state'))
        exact=db.execute("SELECT count(*) FROM signals WHERE ai_status!='UNREVIEWED'").fetchone()[0]
        outcome_rows=db.execute('SELECT count(*) FROM directional_outcomes').fetchone()[0]
        independent_outcome_count=db.execute("""SELECT count(*) FROM
          (SELECT DISTINCT symbol,m5_open,side,horizon_m5_bars FROM directional_outcomes)""").fetchone()[0]
        pnl=db.execute('SELECT count(*) FROM signals WHERE realized_broker_net_pnl_usd IS NOT NULL').fetchone()[0]
        recorded=db.execute("SELECT count(*) FROM signals WHERE source_flags LIKE '%DURABLE_ORDER_LEDGER%'").fetchone()[0]
    os.chmod(database,0o600)
    summary={'schema':'abutron.apex.ai_smc_ict.shadow_evidence.v1',
        'generated_at_utc':now,'status':'RESEARCH_ONLY_NO_EXECUTION_AUTHORITY',
        'observed_deriv_demo_accounts':len(ids),'account_signal_records':count,
        'distinct_market_setups':distinct,'shadow_decisions':distribution,
        'smc_classifications':smc_status,'ledger_states':ledger_states,
        'broker_ledger_linked_records':recorded,'exact_candle_ai_reviews':exact,
        'hypothetical_directional_outcome_rows':outcome_rows,
        'distinct_market_outcome_horizons':independent_outcome_count,
        'verified_realized_net_broker_pnl_records':pnl,
        'spread_fees_slippage_included':False,
        'broker_stop_feasibility_for_untraded_setups':'NOT_VERIFIED',
        'out_of_sample_edge_proven':False,
        'execution_permissions_modified':False,'orders_submitted':0,
        'production_execution_path_modified':False,
        'interpretation':'Counterfactual confirmation evidence only; never execution permission or profit certification.'}
    atomic_json(output/'latest.json',summary)
    print(json.dumps(summary,sort_keys=True,separators=(',',':')))
    return summary

if __name__=='__main__':
    run()
