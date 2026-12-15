#!/usr/bin/env python3
"""Independent research audit of DEMO AI/SMC veto filter decisions.
No order APIs, no trading controls, no reconciliation mutations.
"""
from __future__ import annotations
import collections
import datetime as dt
import hashlib
import json
import os
import sqlite3
import tempfile
import time
from pathlib import Path

ACCOUNTS=Path('/var/lib/apex-signup/accounts.sqlite3')
LEDGER=Path('/var/lib/apex-client-feed/execution-ledger.sqlite3')
ROUTER=Path('/var/lib/apex-client-feed/execution-router')
OUTPUT=Path('/var/lib/apex-ai-smc-evidence/demo-veto-results')
CONFIG=Path('/etc/apex/ai-smc-ict-demo-veto.json')
DECISIONS=frozenset(('VETO_SMC','VETO_AI','HOLD_BAD_EVIDENCE','PASS_NEUTRAL',
    'CONFIRMED_ALL','HOLD_AI','HOLD_SMC','HOLD_ICT'))
SUFFIXES=frozenset(('6207','7593','9244'))

def read_json(p,limit=500000):
    if p.is_symlink() or not p.is_file() or p.stat().st_size>limit:return {}
    try:
        result=json.loads(p.read_text(encoding='utf8'))
        return result if isinstance(result,dict) else {}
    except (OSError,ValueError,UnicodeError):return {}

def ro(path):
    c=sqlite3.connect('file:'+str(path)+'?mode=ro',uri=True,timeout=8)
    c.execute('PRAGMA query_only=ON')
    return c

def collect(now=None):
    when=time.time() if now is None else float(now)
    cfg=read_json(CONFIG)
    if cfg.get('schema')!='abutron.apex.ai_smc_ict.demo_veto_policy.v1':
        raise ValueError('FILTER_POLICY_UNVERIFIED')
    result=[]
    with ro(ACCOUNTS) as c:
        connections=c.execute('''SELECT x.id,x.account_id,substr(x.account_reference,-4),
                 COALESCE(t.effective_enabled,0)
          FROM apex_mt5_connections x LEFT JOIN apex_trade_controls t ON t.connection_id=x.id
          WHERE x.broker='Deriv' AND x.environment='DEMO' AND x.status='CONNECTED' ''').fetchall()
    with ro(LEDGER) as ledger:
        for cid,owner,suffix,enabled in connections:
            if suffix not in SUFFIXES or not isinstance(cid,str) or len(cid)!=32:continue
            p=ROUTER/(cid+'.json')
            r=read_json(p)
            filt=r.get('ai_smc_ict_filter',{})
            if (r.get('connection_id')!=cid or r.get('account_id')!=owner
                or r.get('broker')!='Deriv' or r.get('environment')!='DEMO'
                or not isinstance(filt,dict)
                or filt.get('schema')!='abutron.apex.ai_smc_ict.demo_veto_audit.v1'
                or filt.get('enabled') is not True):
                continue
            try:
                issued=dt.datetime.fromisoformat(r['checked_at_utc'].replace('Z','+00:00')).timestamp()
            except (ValueError,KeyError,TypeError):continue
            if not 0<=when-issued<=100:continue
            for e in filt.get('evaluations',[]) if isinstance(filt.get('evaluations'),list) else []:
                if not isinstance(e,dict) or e.get('decision') not in DECISIONS:continue
                symbol=e.get('symbol');side=e.get('side');bar=e.get('m5_bar_time')
                if (not isinstance(symbol,str) or len(symbol)>80
                    or side not in ('BUY','SELL') or type(bar) is not int or bar%300):
                    continue
                state=ledger.execute('''SELECT state FROM attempts WHERE
                   connection_id=? and symbol=? and side=? and m5_bar_time=?''',
                   (cid,symbol,side,bar)).fetchone()
                result.append({'account_hash':hashlib.sha256(cid.encode()).hexdigest()[:24],
                     'account_suffix':suffix,'execution_switch_on':bool(enabled),
                     'symbol':symbol,'side':side,'m5_bar_time':bar,
                     'decision':e['decision'],'reason':str(e.get('reason',''))[:100],
                     'smc':str(e.get('smc',''))[:60],'ai':str(e.get('ai',''))[:60],
                     'ict':str(e.get('ict',''))[:60],
                     'ict_pattern':str(e.get('ict_pattern') or '')[:80],
                     'ledger_state':state[0] if state else 'NOT_ATTEMPTED',
                     'observed_utc':dt.datetime.fromtimestamp(when,dt.timezone.utc).isoformat()})
    return result,len(connections),cfg.get('enabled') is True

def save(events,count,active,output=OUTPUT):
    p=Path(output)
    p.mkdir(parents=True,exist_ok=True,mode=0o700)
    os.chmod(p,0o700)
    dbpath=p/'first_decisions.sqlite3'
    with sqlite3.connect(str(dbpath),timeout=10) as c:
        c.execute('PRAGMA busy_timeout=10000')
        c.execute('''CREATE TABLE IF NOT EXISTS recorded_decisions (
            account_hash TEXT NOT NULL,account_suffix TEXT NOT NULL,execution_switch_on INTEGER NOT NULL,
            symbol TEXT NOT NULL, side TEXT NOT NULL, m5_bar_time INTEGER NOT NULL,
            decision TEXT NOT NULL,reason TEXT NOT NULL,smc TEXT NOT NULL,ai TEXT NOT NULL,
            ledger_state TEXT NOT NULL,first_observed_utc TEXT NOT NULL,last_observed_utc TEXT NOT NULL,
            PRIMARY KEY(account_hash,symbol,side,m5_bar_time,decision))''')
        existing={r[1] for r in c.execute('PRAGMA table_info(recorded_decisions)')}
        if 'ict' not in existing:c.execute("ALTER TABLE recorded_decisions ADD COLUMN ict TEXT NOT NULL DEFAULT 'NOT_EVALUATED'")
        if 'ict_pattern' not in existing:c.execute("ALTER TABLE recorded_decisions ADD COLUMN ict_pattern TEXT NOT NULL DEFAULT ''")
        c.executemany('''INSERT INTO recorded_decisions
        (account_hash,account_suffix,execution_switch_on,symbol,side,m5_bar_time,
         decision,reason,smc,ai,ledger_state,first_observed_utc,last_observed_utc,
         ict,ict_pattern) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(account_hash,symbol,side,m5_bar_time,decision) DO UPDATE SET
          ledger_state=excluded.ledger_state,last_observed_utc=excluded.last_observed_utc,
          ict=excluded.ict,ict_pattern=excluded.ict_pattern''',
          [(e['account_hash'],e['account_suffix'],int(e['execution_switch_on']),
            e['symbol'],e['side'],e['m5_bar_time'],e['decision'],e['reason'],
            e['smc'],e['ai'],e['ledger_state'],e['observed_utc'],e['observed_utc'],
            e['ict'],e['ict_pattern']) for e in events])
        c.commit()
        if c.execute('PRAGMA quick_check').fetchone()[0]!='ok':
            raise ValueError('AUDIT_DB_INTEGRITY_FAILED')
        groups=dict(c.execute('SELECT decision,COUNT(*) FROM recorded_decisions GROUP BY decision').fetchall())
        by_account=[{'suffix':s,'decision':d,'records':n}
                for s,d,n in c.execute('SELECT account_suffix,decision,COUNT(*) FROM recorded_decisions GROUP BY account_suffix,decision')]
        total=c.execute('SELECT COUNT(*) FROM recorded_decisions').fetchone()[0]
        trade_attempts=dict(c.execute('SELECT ledger_state,COUNT(*) FROM recorded_decisions GROUP BY ledger_state').fetchall())
        enabled_decisions=dict(c.execute('''SELECT decision,COUNT(*) FROM recorded_decisions
            WHERE execution_switch_on=1 GROUP BY decision''').fetchall())
        disabled_decisions=dict(c.execute('''SELECT decision,COUNT(*) FROM recorded_decisions
            WHERE execution_switch_on=0 GROUP BY decision''').fetchall())
        cfg=read_json(CONFIG)
        mandatory_since=cfg.get('updated_at_utc') if cfg.get('mode')=='mandatory_confirm' else None
        try:
            mandatory_timestamp=dt.datetime.fromisoformat(mandatory_since.replace('Z','+00:00')) if mandatory_since else None
            if mandatory_timestamp is None or mandatory_timestamp.tzinfo is None:mandatory_since=None
        except (ValueError,TypeError,AttributeError):mandatory_since=None
        post_mandatory={}
        post_mandatory_total=0
        if mandatory_since:
            post_mandatory=dict(c.execute('''SELECT decision,COUNT(*) FROM recorded_decisions
               WHERE execution_switch_on=1 AND first_observed_utc>=? GROUP BY decision''',(mandatory_since,)).fetchall())
            post_mandatory_total=sum(post_mandatory.values())
    os.chmod(dbpath,0o600)
    report={'schema':'abutron.apex.ai_smc_ict.demo_veto_rollout_audit.v1',
       'generated_at_utc':dt.datetime.now(dt.timezone.utc).isoformat(),
       'filter_enabled':bool(active),'connected_deriv_demo_accounts':count,
       'confirmation_mode':read_json(CONFIG).get('mode','UNVERIFIED') if active else 'DISABLED',
       'observed_this_cycle':len(events),'unique_decision_events':total,
       'decisions':groups,'enabled_account_decisions':enabled_decisions,
       'disabled_account_research_only_decisions':disabled_decisions,
       'by_account':by_account,'linked_ledger_states':trade_attempts,
       'mandatory_activated_at_utc':mandatory_since,
       'post_mandatory_enabled_decisions':post_mandatory,
       'post_mandatory_enabled_total':post_mandatory_total,
       'interpretation':'Filter decisions observed in production; NOT verified P/L, independent market setups or filled orders.',
       'orders_sent_by_audit':0,'execution_authority':'NONE'}
    fd,tmp=tempfile.mkstemp(prefix='.veto-audit-',dir=str(p))
    try:
        with os.fdopen(fd,'w') as f:
            json.dump(report,f,sort_keys=True,indent=2)
            f.flush();os.fsync(f.fileno())
        os.chmod(tmp,0o600);os.replace(tmp,p/'latest.json')
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
    return report

if __name__=='__main__':
    if os.geteuid()!=0:raise RuntimeError('ROOT_ONLY_RESEARCH_EVIDENCE')
    print(json.dumps(save(*collect()),sort_keys=True))
