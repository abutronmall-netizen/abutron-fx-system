#!/usr/bin/python3
"""ABUTRON APEX Phase 2: read-only broker P/L provenance and counterfactual cohorts.
Never modifies trading controls, orders, the Phase 1 journal, or broker feeds.
No performance claims without complete broker-native exit/deal and cost evidence.
"""
import collections
import datetime as dt
import hashlib
import json
import math
import os
import sqlite3
import tempfile
import time
from pathlib import Path

ROOT=Path('/var/lib/apex-ai-smc-evidence')
ACCOUNTS=Path('/var/lib/apex-signup/accounts.sqlite3')
LEDGER=Path('/var/lib/apex-client-feed/execution-ledger.sqlite3')
OBSERVATIONS=Path('/var/lib/apex-smc-shadow/observations.sqlite3')
AUDIT=Path('/var/backups/abutron-6207-reconciliation-release-20261104T002711Z/6207_mt5_exit_reconciliation_audit.json')
ARCHIVE=Path('/var/lib/apex-client-feed/evidence/superadmin-apex-deal-history-v1.json')
OUT=Path('/var/lib/apex-ai-smc-comparison')
NATIVE=Path('/var/lib/apex-broker-deal-evidence/verified_trades.sqlite3')

def ro(file):
    c=sqlite3.connect('file:'+str(file)+'?mode=ro',uri=True,timeout=8)
    c.execute('PRAGMA query_only=ON')
    return c
def read_json(p,size=100000):
    try:
        if p.is_symlink() or not p.is_file() or p.stat().st_size>size:return {}
        x=json.loads(p.read_text())
        return x if isinstance(x,dict) else {}
    except (ValueError,TypeError,OSError,UnicodeError):return {}
def tstamp(value):
    try:
        x=dt.datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return x.timestamp() if x.tzinfo else None
    except (ValueError,TypeError,OverflowError):return None
def json_write(path,info):
    fd,tmp=tempfile.mkstemp(prefix='.phase2-',dir=str(path.parent))
    try:
        with os.fdopen(fd,'w') as f:
            json.dump(info,f,sort_keys=True,indent=2,allow_nan=False)
            f.flush();os.fsync(f.fileno())
        os.chmod(tmp,0o600);os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)

def broker_evidence(c,accounts):
    audit=read_json(AUDIT)
    entries=[];exceptions=[]
    if not (audit.get('schema')=='abutron.apex.6207.closed_verified_from_mt5_history.v1'
        and audit.get('result')=='TWO_BROKER_VERIFIED_CLOSURES_RECONCILED'
        and audit.get('source_report_account_suffix')=='6207'
        and isinstance(audit.get('source_uploaded_xlsx_sha256'),str)
        and len(audit['source_uploaded_xlsx_sha256'])==64
        and isinstance(audit.get('position_exit_evidence'),list)
        and len(audit['position_exit_evidence'])==2):
        return [],['HISTORICAL_6207_REPORT_NOT_VERIFIED']
    cid=next((k for k,v in accounts.items() if v=='6207'),None)
    if cid is None:return [],['VERIFIED_6207_ACCOUNT_NOT_CONNECTED']
    for x in audit['position_exit_evidence']:
        try:
            position=int(x['position']);entry=int(x['entry_deal']);exit_deal=int(x['exit_deal'])
            profit=float(x['profit_usd']);key=x['signal_key']
            if not (position>0 and entry>0 and exit_deal>0 and
                math.isfinite(profit) and isinstance(key,str) and len(key)==64):
                raise ValueError('INVALID_BROKER_ID_OR_PROFIT')
            rows=c.execute("""SELECT signal_key,symbol,side,state,broker_order,broker_deal,
              broker_position,volume,reason FROM attempts
              WHERE connection_id=? AND broker_position=?""",(cid,position)).fetchall()
            if len(rows)!=1:raise ValueError('POSITION_LEDGER_NOT_EXACTLY_ONE')
            signal,sym,side,state,order,deal,pos,vol,reason=rows[0]
            if not (signal==key and sym==x['symbol'] and side==x['side']
              and state=='CLOSED_RECONCILED' and deal==entry and pos==position
              and order>0 and abs(float(vol)-float(x['volume']))<1e-6
              and reason=='CLOSED_BROKER_VERIFIED'):
                raise ValueError('BROKER_LEDGER_EVIDENCE_MISMATCH')
            if tstamp(x.get('exit_time')) is None:
                # The broker report uses YYYY.MM.DD HH:MM:SS, not ISO 8601.
                dt.datetime.strptime(x['exit_time'],'%Y.%m.%d %H:%M:%S')
            entries.append({'account_suffix':'6207','signal_key':signal,
               'position':position,'symbol':sym,'side':side,
               'entry_deal':entry,'exit_deal':exit_deal,
               'reported_trade_profit_usd':round(profit,2),
               'commission_verified':False,'fees_verified':False,'swap_verified':False,
               'realized_net_pnl_usd':None,
               'provenance':'2026-11-04 broker MT5 account history reconciliation audit'})
        except (KeyError,TypeError,ValueError,sqlite3.Error) as err:
            exceptions.append(type(err).__name__+':'+str(err)[:85])
    if len(entries)!=2:return [],['INCOMPLETE_HISTORICAL_EXIT_SET']+exceptions
    return entries,exceptions

def native_closed_provenance(accounts):
    """Cross-verify read-only broker-exported closing deals against the live ledger
    and Phase 1 journal. Trade-deal component P/L is NOT account net profit.
    """
    summary={'source':'authenticated broker-history exporter + strict native importer',
       'status':'NOT_AVAILABLE','native_rows_seen':0,
       'strict_broker_ledger_journal_matches':0,
       'component_gross_profit_usd':None,'component_commission_usd':None,
       'component_swap_usd':None,'component_fee_usd':None,
       'component_net_usd':None,'full_account_net_pnl_verified_positions':0,
       'by_smc_classification_retrospective_only':{},'by_ai_classification_retrospective_only':{},
       'matched_per_account':{},'exceptions':[],
       'interpretation':'Broker trade-deal components, retrospective only; not a prospective AI/SMC win rate or verified full account profit.'}
    if NATIVE.is_symlink() or not NATIVE.is_file():
        summary['exceptions'].append('NATIVE_BROKER_IMPORT_NOT_FOUND')
        return summary
    seen_signals=set();seen_positions=set()
    totals={k:0.0 for k in ('gross','commission','fee','swap','net')}
    by_smc=collections.defaultdict(lambda:{'positions':0,'deal_component_net_usd':0.0})
    by_ai=collections.defaultdict(lambda:{'positions':0,'deal_component_net_usd':0.0})
    try:
        with ro(NATIVE) as source,ro(LEDGER) as ledger,ro(ROOT/'confirmation.sqlite3') as journal:
            if any(c.execute('PRAGMA quick_check').fetchone()[0]!='ok' for c in (source,ledger,journal)):
                summary['exceptions'].append('SOURCE_DATABASE_INTEGRITY_FAILED')
                return summary
            rows=source.execute("""SELECT account_suffix,signal_key,broker_position,symbol,side,volume,
                      entry_deal,gross_profit_usd,commission_usd,fee_usd,swap_usd,
                      deal_component_net_usd,source_export_sha256,
                      independent_nontrade_fee_verification
                      FROM broker_closed_trades""").fetchall()
            summary['native_rows_seen']=len(rows)
            for row in rows:
                suffix,key,position,symbol,side,volume,entry,gross,commission,fee,swap,net,sha,independent=row
                reason=None
                try:
                    if suffix not in ('9244','6207','7593') or suffix not in accounts.values():
                        raise ValueError('UNRECOGNIZED_ACCOUNT')
                    if (not isinstance(key,str) or len(key)!=64 or
                        not isinstance(sha,str) or len(sha)!=64 or
                        any(ch not in '0123456789abcdef' for ch in sha.lower())):
                        raise ValueError('UNTRUSTED_SIGNAL_OR_EXPORT_SHA')
                    if (key in seen_signals or (suffix,position) in seen_positions):
                        raise ValueError('DUPLICATED_SIGNAL_OR_POSITION')
                    seen_signals.add(key);seen_positions.add((suffix,position))
                    nums=[float(x) for x in (volume,gross,commission,fee,swap,net)]
                    if not all(math.isfinite(x) for x in nums) or nums[0]<=0:
                        raise ValueError('INVALID_BROKER_COMPONENT_NUMBER')
                    if abs(round(sum(nums[1:5]),2)-nums[5])>0.011:
                        raise ValueError('BROKER_COST_COMPONENT_MISMATCH')
                    matching_account=next((cid for cid,s in accounts.items() if s==suffix),None)
                    if matching_account is None:raise ValueError('MISSING_ACCOUNT_BINDING')
                    lr=ledger.execute("""SELECT connection_id,broker,environment,broker_server,
                         symbol,side,state,broker_deal,broker_position,volume,reason
                         FROM attempts WHERE signal_key=?""",(key,)).fetchone()
                    if (lr is None or lr[0]!=matching_account or lr[1]!='Deriv' or
                        lr[2]!='DEMO' or lr[3]!='Deriv-Demo' or lr[4]!=symbol or
                        lr[5]!=side or lr[6]!='CLOSED_RECONCILED' or
                        lr[7]!=entry or lr[8]!=position or lr[9] is None or
                        abs(float(lr[9])-float(volume))>0.00001 or
                        lr[10] not in ('CLOSED_BROKER_VERIFIED','CLOSED_BROKER_VERIFIED_BEFORE_OPEN_ACK')):
                        raise ValueError('BROKER_LEDGER_IDENTITY_MISMATCH')
                    jr=journal.execute("""SELECT smc_status,ai_status,ledger_state,broker_position,
                         symbol,side FROM signals WHERE signal_key=?""",(key,)).fetchone()
                    if (jr is None or jr[2]!='CLOSED_RECONCILED' or jr[3]!=position or
                        jr[4]!=symbol or jr[5]!=side):
                        raise ValueError('PHASE1_JOURNAL_IDENTITY_MISMATCH')
                except (ValueError,TypeError,IndexError,StopIteration) as exc:
                    reason=str(exc)[:100]
                if reason:
                    summary['exceptions'].append(reason)
                    continue
                summary['strict_broker_ledger_journal_matches']+=1
                summary['matched_per_account'][suffix]=summary['matched_per_account'].get(suffix,0)+1
                for k,v in zip(totals,nums[1:5]+[nums[5]]):totals[k]+=v
                if independent==1:summary['full_account_net_pnl_verified_positions']+=1
                for container,classification in ((by_smc,jr[0]),(by_ai,jr[1])):
                    container[classification]['positions']+=1
                    container[classification]['deal_component_net_usd']+=nums[5]
        summary['status']='BROKER_COMPONENTS_RECONCILED_NOT_ACCOUNT_NET'
        if summary['strict_broker_ledger_journal_matches']:
            for key,value in totals.items():
                summary['component_'+('gross_profit' if key=='gross' else key)+
                    '_usd' if key!='net' else 'component_net_usd']=round(value,2)
        summary['by_smc_classification_retrospective_only']={
            k:{'positions':v['positions'],'deal_component_net_usd':round(v['deal_component_net_usd'],2)}
            for k,v in sorted(by_smc.items())}
        summary['by_ai_classification_retrospective_only']={
            k:{'positions':v['positions'],'deal_component_net_usd':round(v['deal_component_net_usd'],2)}
            for k,v in sorted(by_ai.items())}
        # Account-level costs (nontrade charges) and timestamped prospective AI/SMC
        # confirmation must be proven separately before strategy permission.
        return summary
    except (sqlite3.Error,OSError,ValueError) as exc:
        summary['status']='UNTRUSTED_NATIVE_EVIDENCE'
        summary['exceptions'].append(type(exc).__name__+':'+str(exc)[:100])
        return summary


def market_cohorts(db):
    # One market setup may be observed by three accounts. Never call those
    # three independent strategy successes or add their returns three times.
    rows=db.execute("""SELECT s.symbol,s.m5_open,s.side,s.smc_status,
           s.ai_status,s.ai_reviewed_utc,s.ledger_state,
           o.horizon_m5_bars,o.directional_bps,o.direction_correct
         FROM signals s LEFT JOIN directional_outcomes o
          USING(account_hash,symbol,m5_open,side)""").fetchall()
    sets={}
    for sym,bar,side,smc,ai,when,ledger,horizon,bps,correct in rows:
        key=(sym,bar,side)
        e=sets.setdefault(key,{'smc':set(),'ai':set(),'review_times':set(),
            'ledger':set(),'horizons':collections.defaultdict(set)})
        e['smc'].add(smc);e['ai'].add(ai);e['ledger'].add(ledger)
        if when:e['review_times'].add(when)
        if horizon is not None:e['horizons'][horizon].add((round(bps,6),int(correct)))
    cohorts={
       'APEX_BASELINE':lambda e:True,
       'AI_AGREED_RETROSPECTIVE':lambda e:e['ai']=={'AGREED'},
       'SMC_CONFIRMED_RETROSPECTIVE':lambda e:e['smc']=='RESEARCH_CONFIRMED',
       'AI_AND_SMC_RETROSPECTIVE':lambda e:e['ai']=={'AGREED'} and e['smc']=='RESEARCH_CONFIRMED'
    }
    normalized={};disagreements=0
    for key,e in sets.items():
        if len(e['smc'])!=1 or len(e['ai'])>2:
            disagreements+=1;continue
        e['smc']=next(iter(e['smc']))
        # Account-specific AI review availability may differ; any match is
        # labelled retrospective and MUST NOT be presented as pre-trade.
        e['ai']={'AGREED'} if 'AGREED' in e['ai'] else e['ai']
        normalized[key]=e
    results={}
    for name,fn in cohorts.items():
        selected=[e for e in normalized.values() if fn(e)]
        horizons={}
        for h in (3,6):
            verified=[next(iter(e['horizons'][h])) for e in selected
                if len(e['horizons'][h])==1]
            horizons[str(h)]={'independent_market_setups_with_directional_outcome':len(verified),
                'directional_correct_count':sum(v[1] for v in verified),
                'directional_accuracy_pct':round(100*sum(v[1] for v in verified)/len(verified),2)
                   if verified else None,
                'mean_directional_bps':round(sum(v[0] for v in verified)/len(verified),4)
                   if verified else None,
                'realized_net_broker_pnl_usd':None,'interpretation':'OHLC-only proxy, NOT trade performance'}
        results[name]={'distinct_market_setups':len(selected),'horizons_m5_bars':horizons}
    return results,len(normalized),disagreements
def run(output=OUT):
    if os.geteuid()!=0:raise RuntimeError('ROOT_ONLY_RESEARCH_READ')
    with ro(ACCOUNTS) as c:
        ids=dict(c.execute("""SELECT id,substr(account_reference,-4) FROM apex_mt5_connections
            WHERE broker='Deriv' AND environment='DEMO'""").fetchall())
    with ro(LEDGER) as c:
        if c.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise ValueError('EXECUTION_LEDGER_INVALID')
        closed=c.execute("SELECT COUNT(*) FROM attempts WHERE state='CLOSED_RECONCILED'").fetchone()[0]
        live=c.execute("SELECT COUNT(*) FROM attempts WHERE state='OPEN_PROTECTED'").fetchone()[0]
        broker,exceptions=broker_evidence(c,ids)
        verified_keys={item['signal_key'] for item in broker}
        if len(verified_keys)!=len(broker):raise ValueError('BROKER_EXIT_EVIDENCE_DUPLICATED')
    with ro(ROOT/'confirmation.sqlite3') as c:
        if c.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise ValueError('PHASE1_JOURNAL_INVALID')
        cohorts,market_count,conflict=market_cohorts(c)
        closed_journal=c.execute("SELECT count(*) FROM signals WHERE ledger_state='CLOSED_RECONCILED'").fetchone()[0]
        matched=c.execute("SELECT signal_key FROM signals WHERE ledger_state='CLOSED_RECONCILED'").fetchall()
        present={x[0] for x in matched}
        actual_matched=[x for x in broker if x['signal_key'] in present]
        exact_ai=c.execute("SELECT COUNT(*) FROM signals WHERE ai_status='AGREED'").fetchone()[0]
        postdecision=0;predecision=0;unverifiable=0
        with ro(LEDGER) as ledger:
            for key,when,bar in c.execute("""SELECT signal_key,ai_reviewed_utc,m5_open
              FROM signals WHERE ai_reviewed_utc IS NOT NULL"""):
                stamp=tstamp(when)
                if stamp is None:unverifiable+=1;continue
                row=ledger.execute("SELECT created_at_utc FROM attempts WHERE signal_key=?",(key,)).fetchone()
                if not row:unverifiable+=1;continue
                creation=tstamp(row[0])
                if creation is None:unverifiable+=1;continue
                if stamp<=creation:predecision+=1
                else:postdecision+=1
    native_proof=native_closed_provenance(ids)
    archived=read_json(ARCHIVE)
    separate_archive={'archived_broker_net_pnl_positions':0,'archived_net_total_usd':None,
        'eligible_for_apex_strategy_comparison':False}
    if (archived.get('schema')=='abutron.apex.owner.deal_history.v1'
        and archived.get('historical_close_deals_verified') is True
        and archived.get('environment')=='DEMO' and archived.get('login_suffix')=='6207'
        and len(archived.get('positions',[]))==3):
        separate_archive['archived_broker_net_pnl_positions']=3
        separate_archive['archived_net_total_usd']=round(sum(float(x['net_usd']) for x in archived['positions']),2)
    out=Path(output);out.mkdir(parents=True,exist_ok=True,mode=0o700);out.chmod(0o700)
    report={'schema':'abutron.apex.ai_smc_phase2.provenance_comparison.v1',
      'generated_at_utc':dt.datetime.now(dt.timezone.utc).isoformat(),
      'execution_authority':'NONE_READ_ONLY',
      'accounts_observed':len(ids),'closed_broker_reconciled_ledger_rows':closed,
      'open_broker_protected_ledger_rows':live,
      'closed_ledger_records_present_in_phase1_journal':closed_journal,
      'verified_report_exit_deal_matches':len(actual_matched),
      'reported_profit_sum_usd_cost_basis_unverified':round(sum(x['reported_trade_profit_usd'] for x in actual_matched),2),
      'reported_profit_not_net':True,'verified_net_closed_positions':0,
      'missing_verified_cost_complete_net_exits':closed,
      'broker_match_exceptions':exceptions,'broker_exit_evidence':actual_matched,
      'native_broker_closed_deal_components':native_proof,
      'historical_separate_archive':separate_archive,
      'retrospective_directional_comparisons':cohorts,
      'independent_market_setups':market_count,
      'market_conflicting_evidence_skipped':conflict,
      'ai_agreements_account_observations':exact_ai,
      'ai_review_before_real_order_recorded':predecision,
      'ai_review_after_real_order_recorded':postdecision,
      'ai_pretrade_timing_unverifiable':unverifiable,
      'realized_net_pnl_by_strategy':None,'portfolio_drawdown_by_strategy':None,
      'fee_slippage_spread_basis_complete':False,
      'independent_out_of_sample_profit_edge_proven':False,
      'safe_to_authorize_ai_smc_trades':False,
      'no_orders_submitted':True,'no_account_or_order_code_changed':True,
      'next_data_dependency':'independent nontrade account charges and full-account reconciliation, verified pre-order AI/SMC timestamps, and out-of-sample predictive validation'}
    json_write(out/'latest.json',report)
    print(json.dumps({k:v for k,v in report.items() if k not in ('broker_exit_evidence','retrospective_directional_comparisons')},sort_keys=True))
    return report

if __name__=='__main__':run()
