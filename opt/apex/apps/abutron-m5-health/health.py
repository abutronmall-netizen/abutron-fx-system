#!/usr/bin/python3
"""ABUTRON APEX M5 monitor. Read-only broker evidence; no order/model APIs."""
from __future__ import annotations
import argparse,collections,datetime as dt,json,os,stat,tempfile,time
from pathlib import Path
OUT=Path('/var/lib/abutron-m5-health/latest.json')
DERIV=Path('/var/lib/apex/operator-live')
FP=Path('/var/lib/abutron-fpmarkets-feed/partial/35b81a287b6a030f2f46ff426b135e6c.json')
FPS=Path('/var/lib/abutron-fp-scanner/partial-latest.json')
AI=Path('/var/lib/abutron-scanner-llm/latest.json')
ROUTE=Path('/var/lib/apex-client-feed/execution-router')
ACT=Path('/var/lib/abutron-fp-execution/activation/latest.json')
REC=Path('/var/lib/abutron-fp-execution/reconciliation/latest.json')
def read(path):
    st=path.lstat()
    if not stat.S_ISREG(st.st_mode) or not 2<=st.st_size<=<num>:
        raise ValueError('UNSAFE_OR_OVERSIZED_JSON')
    with path.open('rb') as f:
        before=os.fstat(f.fileno());body=f.read(<num>);after=os.fstat(f.fileno())
    if (before.st_ino,before.st_size,before.st_mtime_ns)!=(after.st_ino,after.st_size,after.st_mtime_ns):
        raise ValueError('RACED_JSON')
    return json.loads(body)
def age(path,now):return round(now-path.stat().st_mtime,1)
def safe(fn):
    try:return fn()
    except (OSError,ValueError,TypeError,KeyError,IndexError,OverflowError,UnicodeError) as e:
        return {'status':'EVIDENCE_UNAVAILABLE','reason_type':type(e).__name__}
def proposals(rows,bars,now,timekey):
    out=[]
    for x in rows:
        if x.get('proposal') not in ('BUY','SELL'):continue
        sym=x.get('symbol');bar=x.get(timekey)
        if sym not in bars or type(bar)!=int or bars[sym]['M5'][-1]['time']!=bar:continue
        seconds=round(now-bar-300,1)
        out.append({'symbol':sym,'direction':x['proposal'],'close_age_s':seconds,
                    'within_240s':0<=seconds<=240})
    return out
def deriv(now):
    market=DERIV/'native-market.json';scanner=DERIV/'native-scanner.json'
    m=read(market);s=read(scanner);a=read(AI)
    if m.get('schema')!='apex.mt5.market.v1' or m.get('source')!='Deriv DEMO MT5' or m.get('execution_enabled') is not False:
        raise ValueError('DERIV_NATIVE_UNTRUSTED')
    if s.get('schema')!='apex.scanner.shadow.v1' or s.get('orders_enabled') is not False:
        raise ValueError('DERIV_SCANNER_UNTRUSTED')
    bars=m['data']
    if len(bars)!=13 or len(s['instruments'])!=13:raise ValueError('DERIV_COVERAGE_INCOMPLETE')
    ages=[round(now-b['M5'][-1]['time']-300,1) for b in bars.values()]
    p=proposals(s['instruments'],bars,now,'last_closed_m5')
    return {'status':'READ_ONLY','market_age_s':age(market,now),
            'scanner_age_s':age(scanner,now),'ai_age_s':age(AI,now),
            'ai_model':a.get('model'),'ai_status':a.get('status'),
            'symbols':13,'m5_close_age_min_s':min(ages),'m5_close_age_max_s':max(ages),
            'proposals':p,'candidates':len(p)}
def fp(now):
    m=read(FP);s=read(FPS)
    if m.get('schema')!='abutron.fpmarkets.native.partial.readonly.v1' or m.get('account_mode')!='DEMO' or m.get('execution_enabled') is not False:
        raise ValueError('FP_SOURCE_UNTRUSTED')
    if s.get('status')!='FP_SCANNER_PARTIAL_READONLY' or s.get('orders_enabled') is not False:
        raise ValueError('FP_SCANNER_UNTRUSTED')
    bars=m['bars'];mapping=m['mapping']
    if len(mapping)!=13 or not bars:raise ValueError('FP_MAPPING_INCOMPLETE')
    ages=[round(now-b['M5'][-1]['time']-300,1) for b in bars.values()]
    p=proposals(s['instruments'],bars,now,'m5_closed_bar')
    return {'status':'READ_ONLY_PARTIAL','native_age_s':age(FP,now),
            'scanner_age_s':age(FPS,now),'verified_symbols':len(bars),
            'requested_symbols':13,'unavailable_symbols':[x for x in mapping if x not in bars],
            'm5_close_age_min_s':min(ages),'m5_close_age_max_s':max(ages),
            'proposals':p,'candidates':len(p)}
def gates(now):
    counts=collections.Counter();rows=0
    for p in ROUTE.glob('*.json'):
        if p.name=='summary.json' or now-p.stat().st_mtime>120:continue
        doc=read(p)
        if doc.get('mode') not in ('dispatch','inspect'):continue
        if doc.get('broker')!='Deriv':continue
        rows+=1
        for item in set(doc.get('blockers',[])):
            if isinstance(item,str) and len(item)<120:counts[item]+=1
    a=read(ACT);r=read(REC)
    return {'router_rows':rows,'deriv_blockers':dict(counts),
            'fp_activation':a.get('status'),'fp_effective_enabled':a.get('effective_enabled'),
            'fp_reconciliation':r.get('status'),'fp_blockers':r.get('blockers',[])[:12]}
def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--dry-run',action='store_true')
    parser.add_argument('--self-test',action='store_true')
    args=parser.parse_args()
    if args.self_test:
        assert proposals([{'symbol':'x','proposal':'SELL','last_closed_m5':300}],
           {'x':{'M5':[{'time':300}]}},610,'last_closed_m5')[0]['within_240s']
        assert not proposals([{'symbol':'x','proposal':'HOLD','last_closed_m5':300}],
           {'x':{'M5':[{'time':300}]}},610,'last_closed_m5')
        print('M5_READONLY_SELF_TEST_PASS');return
    now=time.time()
    doc={'schema':'abutron.apex.m5.readonly.health.v1',
         'generated_at_utc':dt.datetime.fromtimestamp(now,dt.timezone.utc).isoformat(),
         'order_io':False,'changes_trading_controls':False,
         'deriv':safe(lambda:deriv(now)),'fp':safe(lambda:fp(now)),
         'gates':safe(lambda:gates(now))}
    if args.dry_run:print(json.dumps(doc,sort_keys=True));return
    OUT.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    fd,path=tempfile.mkstemp(prefix='.m5-',dir=str(OUT.parent))
    try:
        with os.fdopen(fd,'w') as f:
            json.dump(doc,f,sort_keys=True,indent=2,allow_nan=False)
            f.flush();os.fsync(f.fileno())
        os.chmod(path,0o600);os.replace(path,OUT)
    finally:
        if os.path.exists(path):os.unlink(path)
    print(json.dumps({'status':'M5_READONLY_REPORT_PUBLISHED',
        'deriv_candidates':doc['deriv'].get('candidates'),
        'fp_candidates':doc['fp'].get('candidates'),'order_io':False}))
if __name__=='__main__':main()

