#!/usr/bin/env python3
"""Verify and attach TradingAgents research to a quantum/native order identity.
Advisory is telemetry only; NEVER an execution permission or veto.
"""
from __future__ import annotations
import datetime as dt,hashlib,json,re,stat
from pathlib import Path
REVIEW_ROOT=Path('/var/lib/abutron-tradingagents-quant-advisory/reviews')
HEX64=re.compile('^[0-9a-f]{64}$')
def evidence(candidate):
    keys=('symbol','side','signal_m5','entry_m5','signal_bar_sha256','model_version')
    if any(k not in candidate for k in keys):return {'status':'ADVISORY_REFERENCE_INCOMPLETE','execution_authority':False}
    key=hashlib.sha256(json.dumps((candidate['symbol'],candidate['side'],
       candidate['signal_m5'],candidate['entry_m5'],
       candidate['signal_bar_sha256']),separators=(',',':')).encode()).hexdigest()
    path=REVIEW_ROOT/(key+'.json')
    if path.is_symlink() or not path.is_file():
        return {'status':'NOT_AVAILABLE','execution_authority':False,
                'source_signal_key':key}
    st=path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_size>25000 or st.st_size<=20:
        return {'status':'REJECTED_UNTRUSTED_FILE','execution_authority':False}
    try:
        raw=path.read_bytes();r=json.loads(raw)
        ts=dt.datetime.fromisoformat(str(r['checked_at_utc']).replace('Z','+00:00'))
        if ts.tzinfo is None:raise ValueError('NO_TIMEZONE')
        is_linked=(r.get('schema')=='abutron.tradingagents.quant_broker_only_advisory.v1'
           and r.get('source_signal_key')==key and r.get('symbol')==candidate['symbol']
           and r.get('side')==candidate['side']
           and r.get('signal_m5')==candidate['signal_m5']
           and r.get('future_entry_m5')==candidate['entry_m5']
           and r.get('signal_bar_sha256')==candidate['signal_bar_sha256']
           and candidate['model_version'] in r.get('frozen_model_versions',[])
           and r.get('framework')=='TradingAgentsGraph selective broker-only analyst'
           and r.get('trading_authority') is False
           and r.get('orders_submitted')==0
           and ts.timestamp()<candidate['entry_m5']
           and r.get('status')=='ADVISORY_COMPLETED'
           and r.get('advisory_direction') in ('BUY','SELL','HOLD')
           and isinstance(r.get('evidence_sha256'),str)
           and bool(HEX64.fullmatch(r['evidence_sha256'])))
        if not is_linked:
            return {'status':'INVALID_OR_STALE_ADVISORY_NO_AUTHORITY',
                    'execution_authority':False}
        return {'status':'LINKED_VALID_ADVISORY',
         'review_sha256':hashlib.sha256(raw).hexdigest(),
         'reviewed_at_utc':r['checked_at_utc'],
         'source_signal_key':key,
         'model':r['tradingagents_model'],
         'framework':r['framework'],
         'advisory_direction':r['advisory_direction'],
         'agreement_with_quant_side':r['advisory_direction']==candidate['side'],
         'evidence_sha256':r['evidence_sha256'],
         'execution_authority':False}
    except (OSError,ValueError,TypeError,KeyError,OverflowError):
        return {'status':'UNREADABLE_ADVISORY_NO_AUTHORITY',
                'execution_authority':False}
