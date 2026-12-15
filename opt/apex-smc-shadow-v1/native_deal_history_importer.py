#!/usr/bin/python3
"""ABUTRON APEX Deriv DEMO authentic broker deal-history importer.
No MT5 launches; no market/order API; never changes trading DBs or EAs.
Each source is an account- and session-bound output of the read-only MQL5 exporter.
"""
from __future__ import annotations
import csv,datetime as dt,hashlib,json,math,os,sqlite3,tempfile,time
from pathlib import Path
DB=Path('/var/lib/apex-signup/accounts.sqlite3')
LEDGER=Path('/var/lib/apex-client-feed/execution-ledger.sqlite3')
OUTPUT=Path('/var/lib/apex-broker-deal-evidence')
FEED=Path('/var/lib/apex-client-feed')
EXPECTED=('ticket','position_id','order_id','time_utc','type','entry','reason','magic','symbol','volume','price','profit','commission','fee','swap')
SUFFIXES=('9244','6207','7593')
SCHEMA='ABUTRON_APEX_DEAL_HISTORY_V2'
MAX_FILE_BYTES=30_000_000
MAX_DEALS=200000
def ro(file):
    c=sqlite3.connect('file:'+str(file)+'?mode=ro',uri=True,timeout=8)
    c.execute('PRAGMA query_only=ON')
    return c
def number(value):
    v=float(value)
    if not math.isfinite(v):raise ValueError('INVALID_FLOAT')
    return v
def positive_id(x):
    v=int(x)
    if v<=0:raise ValueError('INVALID_ID')
    return v
def account_rows():
    with ro(DB) as c:
        rows=c.execute("""SELECT id,account_reference,broker_server,status
              FROM apex_mt5_connections WHERE broker='Deriv' AND environment='DEMO'
              ORDER BY account_reference""").fetchall()
    mapping={}
    for cid,login,server,status in rows:
        suffix=str(login)[-4:]
        if suffix not in SUFFIXES:continue
        if (not isinstance(cid,str) or len(cid)!=32 or not str(login).isdigit()
            or server!='Deriv-Demo' or suffix in mapping):
            raise ValueError('BROKER_ACCOUNT_IDENTITY_AMBIGUOUS')
        mapping[suffix]=(cid,str(login),server,status)
    if set(mapping)!=set(SUFFIXES):raise ValueError('REQUIRED_DEMO_ACCOUNTS_MISSING')
    return mapping
def source(suffix,identity):
    cid,login,server,status=identity
    if status!='CONNECTED':return None,'BROKER_ACCOUNT_DISCONNECTED'
    root=Path('/var/lib/private')/('abutron-client-mt5-'+cid)
    h=root/'worker-health.json'
    feed=FEED/(cid+'.json')
    try:
        a=json.loads(h.read_text())
        b=json.loads(feed.read_text())
        nonce=a['nonce']
        if (a.get('status')!='CONNECTED' or len(nonce)!=32 or
            not b.get('broker_data_verified') or time.time()-feed.stat().st_mtime>35):
            return None,'NATIVE_ACCOUNT_FEED_NOT_FRESH'
        if suffix in SUFFIXES:
            # Independent, authenticated read-only MT5 terminal. No EA/router/IPC use.
            sid=Path('/var/lib/private')/('abutron-native-readonly-mt5-'+suffix)
            sh=sid/'worker-health.json'
            if sh.is_symlink() or not sh.is_file() or time.time()-sh.stat().st_mtime>35:
                return None,'READONLY_SIDECAR_NOT_FRESH'
            hstat=json.loads(sh.read_text())
            nonce=hstat.get('nonce','')
            if (hstat.get('status')!='CONNECTED' or
                hstat.get('broker_session_identity_verified') is not True or
                hstat.get('native_history_source_authenticated') is not True or
                hstat.get('broker')!='Deriv' or hstat.get('environment')!='DEMO' or
                hstat.get('account_suffix')!=suffix or
                hstat.get('execution_authority') is not False or
                hstat.get('orders_submitted')!=0 or
                hstat.get('native_binary_sha256')!={
                    '6207':'ce2427645705e05218b366e68b32d4ae1b397b0595c8a29a97ca669cb<num>',
                    '7593':'b120612dd199b62107bec0a419a7c293f65c4ec4c23482a7c944884305251d2d',
                    '9244':'b120612dd199b62107bec0a419a7c293f65c4ec4c23482a7c944884305251d2d'}[suffix] or
                len(nonce)!=32 or not all(c in '0123456789abcdef' for c in nonce)):
                return None,'READONLY_SIDECAR_IDENTITY_UNVERIFIED'
            files=sid/'terminal/MQL5/Files'
            marker=files/'ABUTRON_ISOLATED_READONLY_TERMINAL_V1.txt'
            sf=files/('ABUTRON_SIDECAR_STATUS_V1_'+nonce+'.txt')
            if (marker.is_symlink() or not marker.is_file() or
                marker.read_text().splitlines()!=['ABUTRON_ISOLATED_READONLY_TERMINAL_V1',login,nonce] or
                sf.is_symlink() or not sf.is_file() or time.time()-sf.stat().st_mtime>30):
                return None,'READONLY_SIDECAR_MARKER_OR_PROOF_MISSING'
            parts=sf.read_text().splitlines()
            if (len(parts)!=12 or parts[:5]!=['ABUTRON_SIDECAR_STATUS_V1',nonce,login,'Deriv-Demo','DEMO'] or
                parts[-1]!='NO_ORDER_FUNCTIONS' or
                not 0<=time.time()-int(parts[5])<=30):
                return None,'READONLY_SIDECAR_ACCOUNT_PROOF_INVALID'
            path=files/('ABUTRON_APEX_DEAL_HISTORY_V2_'+nonce+'.tsv')
        else:
            path=root/'terminal/MQL5/Files'/('ABUTRON_APEX_DEAL_HISTORY_V2_'+nonce+'.tsv')
        if path.is_symlink() or not path.is_file():return None,'AWAITING_READONLY_MQL5_HISTORY_EXPORT'
        st=path.stat()
        if st.st_size<110 or st.st_size>MAX_FILE_BYTES:return None,'BROKER_EXPORT_FILE_SIZE_INVALID'
        # One-shot script must finish closing/flushing the export before ingestion.
        if time.time()-st.st_mtime<3:return None,'EXPORT_WRITE_NOT_SETTLED'
        lines=path.read_text(encoding='utf-8-sig').splitlines()
        if len(lines)<7 or lines[:4]!=[SCHEMA,nonce,login,server] or lines[5]!='DEMO':
            return None,'BROKER_EXPORT_SESSION_MISMATCH'
        timestamp=positive_id(lines[4])
        if not 0<=time.time()-timestamp<=86400:return None,'BROKER_EXPORT_STALE_OR_FUTURE'
        if lines[6].split('\t')!=list(EXPECTED):return None,'BROKER_EXPORT_SCHEMA_INVALID'
        if not 1<=len(lines)-7<=MAX_DEALS:return None,'BROKER_EXPORT_EMPTY_OR_OVERSIZED'
        deals={};ids=set()
        for record in csv.DictReader(lines[6:],delimiter='\t'):
            if set(record)!=set(EXPECTED) or None in record.values():raise ValueError('BROKER_DEAL_ROW_CORRUPT')
            record={k:record[k] for k in EXPECTED}
            ticket=positive_id(record['ticket'])
            if ticket in ids:raise ValueError('DUPLICATE_BROKER_DEAL')
            ids.add(ticket)
            record['ticket']=ticket
            for key in ('position_id','order_id','time_utc'):record[key]=positive_id(record[key])
            for key in ('type','entry','reason','magic'):record[key]=int(record[key])
            for key in ('volume','price','profit','commission','fee','swap'):record[key]=number(record[key])
            if record['type'] not in (0,1) or record['entry'] not in (0,1,2,3):
                raise ValueError('UNSUPPORTED_BROKER_DEAL_KIND')
            if not record['symbol'] or len(record['symbol'])>100 or record['volume']<=0:
                raise ValueError('INVALID_DEAL_SYMBOL_OR_VOLUME')
            deals.setdefault(record['position_id'],[]).append(record)
        return {'suffix':suffix,'cid':cid,'file':path,'checksum':hashlib.sha256(path.read_bytes()).hexdigest(),
                'exported_at':timestamp,'deals':deals,'total_deals':len(ids)},'OK'
    except (ValueError,TypeError,KeyError,UnicodeError,OSError,json.JSONDecodeError) as exc:
        return None,'INVALID_AUTHENTICATED_EXPORT_'+type(exc).__name__
def match_closed(export,ledger):
    cid=export['cid'];closed=[];reasons={}
    rows=ledger.execute("""SELECT signal_key,symbol,side,volume,broker_order,broker_deal,broker_position,
             state,reason,created_at_utc FROM attempts
             WHERE connection_id=? AND state='CLOSED_RECONCILED'""",(cid,)).fetchall()
    for signal,symbol,side,vol,order,entry_deal,pos,state,reason,created_at in rows:
        reasons['closed_ledger_seen']=reasons.get('closed_ledger_seen',0)+1
        deals=export['deals'].get(pos,[])
        if not deals:reasons['POSITION_NOT_IN_BROKER_EXPORT']=reasons.get('POSITION_NOT_IN_BROKER_EXPORT',0)+1;continue
        ins=[d for d in deals if d['entry']==0]
        outs=[d for d in deals if d['entry']==1]
        if len(ins)!=1 or not outs or len(ins)+len(outs)!=len(deals):
            reasons['AMBIGUOUS_ENTRY_EXIT']=reasons.get('AMBIGUOUS_ENTRY_EXIT',0)+1;continue
        entry=ins[0];type_in=0 if side=='BUY' else 1
        if (not signal or len(signal)!=64 or symbol!=entry['symbol'] or
          entry['type']!=type_in or any(d['type']==type_in or d['symbol']!=symbol for d in outs)
          or entry['ticket']!=entry_deal or entry['order_id']!=order):
            reasons['BROKER_LEDGER_IDENTITY_MISMATCH']=reasons.get('BROKER_LEDGER_IDENTITY_MISMATCH',0)+1;continue
        try:
            # When the historical execution ledger never recorded lot size,
            # accept the exact authenticated broker entry lot after all deal,
            # order, position, symbol and side identities have matched.
            volume=entry['volume'] if vol is None else number(vol)
            if abs(volume-entry['volume'])>0.00001 or abs(sum(d['volume'] for d in outs)-volume)>0.00001:
                reasons['CLOSED_VOLUME_NOT_RECONCILED']=reasons.get('CLOSED_VOLUME_NOT_RECONCILED',0)+1;continue
            if min(d['time_utc'] for d in outs)<entry['time_utc']:
                reasons['EXIT_BEFORE_ENTRY']=reasons.get('EXIT_BEFORE_ENTRY',0)+1;continue
            # All native broker trade-deal components, including entry charges.
            vals={k:round(sum(d[k] for d in deals),2) for k in ('profit','commission','swap','fee')}
            net=round(sum(vals.values()),2)
            closed.append({'account_suffix':export['suffix'],'signal_key':signal,'broker_position':pos,
                'symbol':symbol,'side':side,'volume':volume,'entry_deal':entry_deal,
                'exit_deals':[d['ticket'] for d in outs],'entry_time_server':entry['time_utc'],
                'last_exit_time_server':max(d['time_utc'] for d in outs),
                'gross_profit_usd':vals['profit'],'commission_usd':vals['commission'],
                'fee_usd':vals['fee'],'swap_usd':vals['swap'],
                'broker_trade_deal_component_net_usd':net,
                'trade_deals_complete':True,'separate_nontrade_account_charges_verified':False,
                'export_sha256':export['checksum'],'source_session_exported_at':export['exported_at']})
        except (ValueError,TypeError):
            reasons['BROKER_DEAL_NUMERIC_ERROR']=reasons.get('BROKER_DEAL_NUMERIC_ERROR',0)+1
    return closed,reasons
def atomic_json(file,body):
    fd,tmp=tempfile.mkstemp(prefix='.broker-deal-',dir=str(file.parent))
    try:
        with os.fdopen(fd,'w') as f:
            json.dump(body,f,indent=2,sort_keys=True,allow_nan=False)
            f.flush();os.fsync(f.fileno())
        os.chmod(tmp,0o600);os.replace(tmp,file)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)

def run(output=OUTPUT, accounts=None, ledger_path=LEDGER):
    if os.geteuid()!=0:raise RuntimeError('ROOT_REQUIRED_READONLY_BROKER_INGEST')
    mapping=account_rows() if accounts is None else accounts
    records=[];results=[]
    with ro(ledger_path) as ledger:
        if ledger.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise RuntimeError('LEDGER_CORRUPT')
        for suffix in SUFFIXES:
            evidence,status=source(suffix,mapping[suffix])
            if evidence is None:
                results.append({'account_suffix':suffix,'status':status,
                    'native_deals_seen':0,'verified_closed_positions':0})
                continue
            closed,exclusions=match_closed(evidence,ledger)
            records.extend(closed)
            results.append({'account_suffix':suffix,'status':'BROKER_NATIVE_EXPORT_VERIFIED',
                'native_deals_seen':evidence['total_deals'],
                'verified_closed_positions':len(closed),'excluded_by_reason':exclusions,
                'source_export_sha256':evidence['checksum']})
    output=Path(output);output.mkdir(parents=True,exist_ok=True,mode=0o700)
    output.chmod(0o700)
    path=output/'verified_trades.sqlite3'
    with sqlite3.connect(str(path),timeout=12) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS broker_closed_trades(
          account_suffix TEXT NOT NULL,signal_key TEXT NOT NULL,broker_position INTEGER NOT NULL,
          symbol TEXT NOT NULL,side TEXT NOT NULL,volume REAL NOT NULL,
          entry_deal INTEGER NOT NULL,exit_deals_json TEXT NOT NULL,
          entry_time_server INTEGER NOT NULL,last_exit_time_server INTEGER NOT NULL,
          gross_profit_usd REAL NOT NULL,commission_usd REAL NOT NULL,
          fee_usd REAL NOT NULL,swap_usd REAL NOT NULL,deal_component_net_usd REAL NOT NULL,
          source_export_sha256 TEXT NOT NULL,source_session_exported_at INTEGER NOT NULL,
          independent_nontrade_fee_verification INTEGER NOT NULL DEFAULT 0,
          PRIMARY KEY(account_suffix,broker_position))""")
        for r in records:
            prior=db.execute("""SELECT source_export_sha256,signal_key FROM broker_closed_trades
               WHERE account_suffix=? AND broker_position=?""",
               (r['account_suffix'],r['broker_position'])).fetchone()
            if prior and prior[1]!=r['signal_key']:raise ValueError('CLOSED_POSITION_REBOUND_TO_DIFFERENT_SIGNAL')
            db.execute("""INSERT INTO broker_closed_trades VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0)
                 ON CONFLICT(account_suffix,broker_position) DO UPDATE SET
                 exit_deals_json=excluded.exit_deals_json,
                 last_exit_time_server=excluded.last_exit_time_server,
                 gross_profit_usd=excluded.gross_profit_usd,
                 commission_usd=excluded.commission_usd,fee_usd=excluded.fee_usd,
                 swap_usd=excluded.swap_usd,deal_component_net_usd=excluded.deal_component_net_usd,
                 source_export_sha256=excluded.source_export_sha256,
                 source_session_exported_at=excluded.source_session_exported_at""",
                (r['account_suffix'],r['signal_key'],r['broker_position'],r['symbol'],r['side'],
                 r['volume'],r['entry_deal'],json.dumps(r['exit_deals']),
                 r['entry_time_server'],r['last_exit_time_server'],
                 r['gross_profit_usd'],r['commission_usd'],r['fee_usd'],r['swap_usd'],
                 r['broker_trade_deal_component_net_usd'],r['export_sha256'],
                 r['source_session_exported_at']))
        db.commit()
        assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
        all_rows=db.execute('SELECT count(*) FROM broker_closed_trades').fetchone()[0]
        sums=db.execute('SELECT sum(deal_component_net_usd) FROM broker_closed_trades').fetchone()[0]
    path.chmod(0o600)
    result={'schema':'abutron.apex.deriv_demo.authenticated_deal_history.v1',
        'created_utc':dt.datetime.now(dt.timezone.utc).isoformat(),
        'mode':'READ_ONLY_BROKER_DEAL_IMPORT_NO_MT5_EXECUTION',
        'accounts':results,'closed_broker_positions_verified_total':all_rows,
        'broker_deal_component_net_usd_total':round(float(sums),2) if sums is not None else None,
        'nontrade_account_charges_verified':False,
        'strategy_net_profit_after_all_costs_certified':False,
        'orders_submitted':0,'trade_switches_modified':False,
        'requires_authenticated_session_export':True,
        'warning':'Position-based broker trade deal sums are not full account cash reconciliation unless separate nontrade adjustments are verified.'}
    atomic_json(output/'latest.json',result)
    print(json.dumps(result,sort_keys=True))
    return result
if __name__=='__main__':run()
