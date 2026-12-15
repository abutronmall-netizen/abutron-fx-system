#!/usr/bin/python3
"""Root-only, no-order, redacted ABUTRON AI + SMC + ICT operator status publisher."""
from __future__ import annotations
import datetime as dt
import json
import os
import pwd
import sqlite3
import tempfile
from pathlib import Path

ROOT=Path('/var/lib/apex/operator-live')
OUT=ROOT/'ai-smc-ict-status.json'
POLICY=Path('/etc/apex/ai-smc-ict-demo-veto.json')
ACCOUNTS=Path('/var/lib/apex-signup/accounts.sqlite3')
LEDGER=Path('/var/lib/apex-client-feed/execution-ledger.sqlite3')
ROUTER=Path('/var/lib/apex-client-feed/execution-router')
FEEDS=Path('/var/lib/apex-client-feed')
AUDIT=Path('/var/lib/apex-ai-smc-evidence/demo-veto-results/latest.json')
AUDIT_DB=Path('/var/lib/apex-ai-smc-evidence/demo-veto-results/first_decisions.sqlite3')
SUFFIXES=frozenset(('6207','7593','9244'))
STATES=frozenset(('RESERVED','SUBMISSION_UNKNOWN','BROKER_ACK_UNRECONCILED','OPEN_PROTECTED','UNPROTECTED'))
DECISIONS=frozenset(('CONFIRMED_ALL','VETO_SMC','VETO_AI','HOLD_AI','HOLD_SMC','HOLD_ICT','HOLD_BAD_EVIDENCE','PASS_NEUTRAL'))
def read(path, limit=2_000_000):
    if path.is_symlink() or not path.is_file() or not 5<=path.stat().st_size<=limit:
        return {}
    try:
        val=json.loads(path.read_text(encoding='utf8'))
        return val if isinstance(val,dict) else {}
    except (OSError,ValueError,UnicodeError):return {}
def ts(v):
    try:
        t=dt.datetime.fromisoformat(str(v).replace('Z','+00:00'))
        return t.timestamp() if t.tzinfo is not None else None
    except (ValueError,TypeError,OverflowError,AttributeError):return None
def ro(path):
    c=sqlite3.connect('file:'+str(path)+'?mode=ro',uri=True,timeout=8)
    c.execute('PRAGMA query_only=ON')
    return c
def build(now=None):
    now=now or dt.datetime.now(dt.timezone.utc)
    epoch=now.timestamp()
    cfg=read(POLICY,4096)
    if not (cfg.get('schema')=='abutron.apex.ai_smc_ict.demo_veto_policy.v1'
            and cfg.get('environment')=='DERIV_DEMO' and cfg.get('live_allowed') is False
            and cfg.get('mode') in ('mandatory_confirm','veto_only')
            and type(cfg.get('enabled')) is bool):
        raise RuntimeError('UNVERIFIED_MANDATORY_POLICY')
    audit=read(AUDIT)
    with ro(ACCOUNTS) as accounts,ro(LEDGER) as ledger:
        rows=accounts.execute("""SELECT x.id,substr(x.account_reference,-4),
         x.status,COALESCE(t.desired_enabled,0),COALESCE(t.effective_enabled,0)
         FROM apex_mt5_connections x LEFT JOIN apex_trade_controls t ON t.connection_id=x.id
         WHERE x.broker='Deriv' AND x.environment='DEMO'
         AND x.status='CONNECTED' ORDER BY x.account_reference""").fetchall()
        summaries=[]
        for cid,suffix,status,desired,effective in rows:
            if suffix not in SUFFIXES or len(cid)!=32:continue
            actual=read(FEEDS/(cid+'.json'))
            age=ts(actual.get('checked_at_utc'))
            feed_current=bool(actual.get('connection_id')==cid and actual.get('broker_data_verified') is True
                    and actual.get('status')=='BROKER_DATA_VERIFIED_SHADOW'
                    and age is not None and -10<=epoch-age<=170)
            account=actual.get('account') if feed_current and isinstance(actual.get('account'),dict) else {}
            broker_positions=account.get('open_positions') if type(account.get('open_positions')) is int else None
            active=ledger.execute("SELECT COUNT(*) FROM attempts WHERE connection_id=? AND state IN ('RESERVED','SUBMISSION_UNKNOWN','BROKER_ACK_UNRECONCILED','OPEN_PROTECTED','UNPROTECTED')",(cid,)).fetchone()[0]
            research=read(ROUTER/(cid+'.json'))
            st=ts(research.get('checked_at_utc'))
            router_current=(research.get('connection_id')==cid and st is not None and -10<=epoch-st<=110)
            filt=research.get('ai_smc_ict_filter',{}) if router_current else {}
            mismatch=broker_positions is not None and active!=broker_positions
            blockers=[str(x)[:100] for x in research.get('blockers',[]) if isinstance(x,str) and ('MISMATCH' in x or 'EXECUTION_SWITCH_OFF' in x)] if router_current else []
            summaries.append({'account_suffix':suffix,
                  'automatic_trading':'ON' if effective==1 else 'OFF',
                  'desired_enabled':desired==1,'effective_enabled':effective==1,
                  'broker_feed_fresh':feed_current,'broker_open_positions':broker_positions,
                  'ledger_active_positions':active,'broker_ledger_mismatch':mismatch,
                  'safety_hold':bool(mismatch or effective!=1 or not feed_current),
                  'recent_critical_blockers':blockers[:3],
                  'filter_mode':filt.get('mode') if isinstance(filt,dict) else None,
                  'recent_filter_confirmed':filt.get('confirmed') if type(filt.get('confirmed')) is int else None,
                  'recent_filter_held':filt.get('held') if type(filt.get('held')) is int else None})
    events=[]
    if AUDIT_DB.is_file() and not AUDIT_DB.is_symlink():
        with ro(AUDIT_DB) as db:
            for suffix,symbol,side,decision,ai,smc,ict,pattern,observed,enabled,ledger_state in db.execute(
               """SELECT account_suffix,symbol,side,decision,ai,smc,ict,ict_pattern,
                        first_observed_utc,execution_switch_on,ledger_state
                  FROM recorded_decisions ORDER BY first_observed_utc DESC LIMIT 32"""):
                if suffix not in SUFFIXES or decision not in DECISIONS or side not in ('BUY','SELL'):
                    continue
                if not isinstance(symbol,str) or len(symbol)>80 or ts(observed) is None:
                    continue
                events.append({'account_suffix':suffix,'symbol':symbol,'side':side,'decision':decision,
                        'ai':str(ai)[:55],'smc':str(smc)[:55],'ict':str(ict)[:55],
                        'ict_pattern':str(pattern or '')[:80],
                        'recorded_at_utc':observed,'account_enabled_when_recorded':bool(enabled),
                        'ledger_state':str(ledger_state)[:40]})
                if len(events)>=16:break
    mode=cfg['mode']
    last_age=ts(audit.get('generated_at_utc'))
    audit_fresh=last_age is not None and -10<=epoch-last_age<=180
    return {'schema':'abutron.apex.ai_smc_ict.operator_status.v1',
            'generated_at_utc':now.isoformat(),'broker':'Deriv','environment':'DEMO',
            'filter_enabled':cfg['enabled'],'confirmation_mode':mode,
            'mandatory_activated_at_utc':cfg.get('updated_at_utc') if mode=='mandatory_confirm' else None,
            'required_positive_confirmations':['QWEN_AI','SMC_DIRECTIONAL_STRUCTURE','ICT_ENTRY_PATTERN'],
            'trade_execution_authority':'EXISTING_APEX_ROUTER_ONLY',
            'live_trading_allowed':False,
            'independent_out_of_sample_edge_proven':False,
            'audited_decisions_fresh':audit_fresh,
            'post_mandatory_enabled_decisions':(audit.get('post_mandatory_enabled_decisions',{}) if audit_fresh else {}),
            'post_mandatory_enabled_total':(audit.get('post_mandatory_enabled_total',0) if audit_fresh else 0),
            'accounts':summaries,'recent_decisions':events,
            'scope_warning':'Filter research decisions are not executed broker orders; broker reconciliation is separate.'}
def publish(doc):
    if os.geteuid()!=0:raise RuntimeError('ROOT_REQUIRED')
    if not ROOT.is_dir() or ROOT.is_symlink():raise RuntimeError('TRUSTED_OPERATOR_PATH_MISSING')
    gid=pwd.getpwnam('apexagent').pw_gid
    payload=json.dumps(doc,indent=2,sort_keys=True,allow_nan=False).encode()
    assert len(payload)<120_000
    fd,tmp=tempfile.mkstemp(prefix='.abutron-ai-model-',dir=ROOT)
    try:
        with os.fdopen(fd,'wb') as out:
            out.write(payload);out.flush();os.fsync(out.fileno())
        os.chown(tmp,0,gid);os.chmod(tmp,0o640);os.replace(tmp,OUT)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
    return {'schema':doc['schema'],'accounts':len(doc['accounts']),
            'decisions':len(doc['recent_decisions']),'mode':doc['confirmation_mode'],
            'generated_at_utc':doc['generated_at_utc']}
if __name__=='__main__':
    print(json.dumps(publish(build()),sort_keys=True))
