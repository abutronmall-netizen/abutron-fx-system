#!/usr/bin/env python3
"""ABUTRON research-only DEMO pre-entry freeze and verified broker-net outcomes.
Score command runs BEFORE a V9 DEMO worker's order-sending code.
Reconcile command reads candidate/receipt, broker archive, and native fees.
Neither command can place orders, modify risk, or promote a model.
"""
import argparse,csv,datetime as dt,hashlib,importlib.machinery,importlib.util,json,math,os,sqlite3,sys,time
from pathlib import Path

UTC=dt.timezone.utc
ROOT=Path('/var/lib/abutron-v9-eight-account-learning')
OUT=ROOT/'net-economics49'
SOURCE=Path('/usr/local/sbin/abutron-v9-v50-native-net-forward-ro')
ACCOUNTS=('6207','7593','9244')
SYMBOL='Volatility 50 Index.0'

def demand(b,msg):
 if not b:raise ValueError(msg)
def ts(s):return dt.datetime.fromisoformat(str(s).replace('Z','+00:00')).timestamp()
def iso(t):return dt.datetime.fromtimestamp(t,UTC).isoformat()
def source():
 loader=importlib.machinery.SourceFileLoader('abutron_preentry_existing',str(SOURCE))
 spec=importlib.util.spec_from_loader(loader.name,loader)
 m=importlib.util.module_from_spec(spec);sys.modules[spec.name]=m;loader.exec_module(m)
 return m
def context():
 raw=(OUT/'models.json').read_bytes();meta=json.loads(raw)
 demand(meta.get('schema')=='abutron.v9.demo.native_net_economics49.candidate.v1'
  and meta.get('approved_for_production') is False
  and meta.get('allow_orders') is False,'RESEARCH_MODEL_SCOPE_CHANGED')
 demand(len(meta.get('model_input_symbols',[]))==26,'CANONICAL_49_SCHEMA_CHANGED')
 return meta,json.loads((ROOT/'latest.json').read_bytes())
def audit_frozen_score(src,db,account,meta,archive):
 """Retain enough ORIGINAL pre-order inputs and model coefficients to replay."""
 db.execute("""create table if not exists preentry_frozen_audit(
   account text not null,bar_closed_utc text not null,side text not null,
   score_created_utc text not null,audit_created_utc text not null,
   source_sample_utc text not null,model_sha256 text not null,
   market_source_sha256 text not null,features_sha256 text not null,
   expected_net_per_lot real not null,
   canonical_49_vector_json text not null,
   model_coefficients_json text not null,
   original_completed_m5_bars_json text not null,
   original_model_symbol_ids_json text not null,
   primary key(account,bar_closed_utc,side))""")
 db.commit()
 path=Path('/var/lib/abutron-v9-production-'+account+'/deriv-native-market.json')
 raw=path.read_bytes();doc=json.loads(raw);sample=float(doc['sample_epoch'])
 demand(doc.get('connected') is True and str(doc.get('login','')).endswith(account),
        'FROZEN_AUDIT_NATIVE_ACCOUNT_MISMATCH')
 demand(0<=time.time()-sample<=120,'FROZEN_AUDIT_SOURCE_STALE')
 bars=doc['instruments'][SYMBOL]['bars']
 closed=[b for b in bars if b[0]+300<=sample]
 demand(len(closed)>=40,'FROZEN_AUDIT_NATIVE_BARS_MISSING')
 bar=iso(int(closed[-1][0])+300)
 original_market_sha=hashlib.sha256(raw).hexdigest()
 vec=src.canonical_at_entry(doc,sample,SYMBOL,meta['model_input_symbols'])
 feature_sha=hashlib.sha256(json.dumps(vec,separators=(',',':')).encode()).hexdigest()
 owner=archive['accounts'][account]['owner_hash']
 added=0;skipped={}
 for side in ('BUY','SELL'):
  row=db.execute("""select score_created_utc,economic_model_sha256,
     economic_model_built_utc,market_source_sha256,features_sha256,
     expected_net_per_lot,source_sample_utc from pre_entry_scores
     where account=? and bar_closed_utc=? and side=?""",
     (account,bar,side)).fetchone()
  if row is None:skipped[side]='NO_SCORE_OR_MODEL';continue
  scored,model_sha,built,market_sha,feat_sha,expected,sample_at=row
  model=meta['models'].get(owner+'|'+SYMBOL+'|'+side)
  if model is None:skipped[side]='NO_MODEL';continue
  coeff_json=json.dumps(model,sort_keys=True,separators=(',',':'))
  coefficient_sha=hashlib.sha256(coeff_json.encode()).hexdigest()
  if (model_sha!=coefficient_sha or market_sha!=original_market_sha
      or feat_sha!=feature_sha or abs(float(expected)-src.prediction(model,vec))>1e-6
      or not(ts(built)<ts(scored)<=time.time() and ts(sample_at)<=ts(scored))):
   skipped[side]='SOURCE_CHANGED_SINCE_FIRST_SCORE'
   continue
  if db.execute('''select 1 from preentry_frozen_audit where
    account=? and bar_closed_utc=? and side=?''',(account,bar,side)).fetchone():
   continue
  db.execute("""insert into preentry_frozen_audit values (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
     (account,bar,side,scored,iso(time.time()),sample_at,coefficient_sha,
      original_market_sha,feature_sha,float(expected),
      json.dumps(vec,separators=(',',':')),coeff_json,
      json.dumps(closed[-120:],separators=(',',':')),
      json.dumps(meta['model_input_symbols'],separators=(',',':'))))
  added+=1
 db.commit()
 return dict(audited=added,excluded=skipped)

def score(account):
 demand(account in ACCOUNTS,'NOT_A_DERIV_DEMO_ACCOUNT')
 src=source();meta,archive=context()
 demand(archive['accounts'][account]['status']=='NATIVE_DEALS_ARCHIVED',
        'ACCOUNT_ARCHIVE_UNVERIFIED')
 demand(ts(meta['built_utc'])<time.time(),'MODEL_NOT_FROZEN')
 src.SUFFIXES=(account,)
 db=src.open_db()
 try:
  added,blocked=src.add_independent_pre_entry_scores(db,meta,archive)
  try:
   audit=audit_frozen_score(src,db,account,meta,archive)
  except (OSError,ValueError,TypeError,KeyError,IndexError,sqlite3.Error) as exc:
   audit=dict(audited=0,excluded={'AUDIT_SOURCE_NOT_REPLAYABLE':str(exc)[:90]})
  latest=db.execute('''select bar_closed_utc,side,score_created_utc,
    expected_net_per_lot from pre_entry_scores where account=?
    order by score_created_utc desc limit 2''',(account,)).fetchall()
  return dict(account=account,new_frozen_preorder_scores=added,excluded=blocked,
              reproducible_source_proofs=audit,latest=latest,research_only=True,orders=0)
 finally:db.close()
def init(db):
 db.execute('''create table if not exists preentry_outcomes (
   account text not null,candidate_id text not null,
   candidate_created_utc text not null,bar_closed_utc text not null,
   score_created_utc text not null,source_sample_utc text not null,
   model_built_utc text not null,economic_model_sha256 text not null,
   market_source_sha256 text not null,features_sha256 text not null,
   side text not null,expected_net_per_lot real not null,
   estimated_cost_per_lot real,proposed_volume real not null,
   predicted_net_usd real not null,proposed_stop_risk_usd real not null,
   receipt_utc text,position_id text,
   entry_utc text,exit_utc text,actual_lots real,actual_net_usd real,
   actual_gross_usd real,commission_usd real,fee_usd real,swap_usd real,
   native_costs_verified integer not null default 0,
   native_exit_reason text,sl_exit integer,tp_exit integer,
   closed_verified integer not null default 0,
   primary key(account,candidate_id))''')
 db.commit()
def latest_candidates(account,start):
 db=Path('/var/lib/abutron-v9-production-'+account+'/engine.db')
 with sqlite3.connect('file:'+str(db)+'?mode=ro',uri=True) as r:
  r.row_factory=sqlite3.Row
  res=r.execute('''select c.candidate_id,c.created_at,c.bar_open,
     c.symbol,c.direction,c.volume,c.stop_risk_usd,
     c.execution_state,c.reason_code,
     r.received_at,r.native_position_ticket,r.mt5_login,r.reconciled_state
     from candidates c left join order_receipts r
     on r.candidate_id=c.candidate_id and r.execution_state='ACK'
     where c.symbol=? and c.created_at>=? order by c.created_at''',
     (SYMBOL,iso(start).replace('+00:00','Z'))).fetchall()
  return [dict(x) for x in res]
def closed_rows(archive,account):
 a=archive['accounts'][account]
 demand(a['status']=='NATIVE_DEALS_ARCHIVED','CLOSED_NATIVE_ARCHIVE_INVALID')
 p=ROOT/'owners'/a['owner_hash']/account/'closed_trades_verified.csv'
 with p.open(newline='') as f:
  return {r['position_id']:r for r in csv.DictReader(f)},a['owner_hash']
def native_fees(ledger,owner,account,closed):
 if ledger is None:return None
 x=ledger.execute('''select net_usd,lots,gross_usd,commission_usd,fee_usd,
    swap_usd,cost_breakdown_verified,native_deal_verified,exit_reason,
    stop_loss_exit,take_profit_exit from observations
    where owner=? and account=? and trade_key=?''',
    (owner,account,closed['trade_key'])).fetchone()
 if not x or x[6]!=1 or x[7]!=1:return None
 try:
  nums=[float(x[i]) for i in range(6)]
  if not all(math.isfinite(z) for z in nums):return None
  if abs(nums[0]-float(closed['pnl']))>.03 or abs(sum(nums[2:])-nums[0])>.03:return None
  if abs(nums[1]-float(closed['lots']))>1e-5:return None
 except (TypeError,ValueError):return None
 return nums,x[8],int(x[9]),int(x[10])
def evaluate(db):
 rows=db.execute('''select expected_net_per_lot,actual_net_usd,native_costs_verified,
   sl_exit,tp_exit from preentry_outcomes where closed_verified=1''').fetchall()
 def calc(data):
  return dict(n=len(data),actual_broker_net_usd=round(sum(r[1] for r in data),4),
      profitable_positions=sum(r[1]>0 for r in data),
      with_verified_native_costs=sum(r[2] for r in data),
      native_sl_exits=sum(r[3]==1 for r in data),
      native_tp_exits=sum(r[4]==1 for r in data),
      average_broker_net_usd=round(sum(r[1] for r in data)/len(data),4) if data else None)
 return calc([r for r in rows if r[0]>0]),calc([r for r in rows if r[0]<=0])
def reconcile():
 src=source();db=src.open_db();init(db)
 meta,archive=context()
 start=ts(json.loads((OUT/'v50_forward_started.json').read_bytes())['forward_start_utc'])
 ledger_path=OUT/'observed_native_economics.sqlite3'
 ledger=(sqlite3.connect('file:'+str(ledger_path)+'?mode=ro',uri=True)
         if ledger_path.exists() else None)
 inserted=updated=fees_added=0;skipped={}
 def skip(k):skipped[k]=skipped.get(k,0)+1
 try:
  for account in ACCOUNTS:
   if (archive['accounts'].get(account,{}).get('status')!='NATIVE_DEALS_ARCHIVED'
       or not archive['accounts'].get(account,{}).get('owner_hash')):
    skip('ACCOUNT_NATIVE_ARCHIVE_UNVERIFIED_'+account)
    continue
   closes,owner=closed_rows(archive,account)
   for c in latest_candidates(account,start):
    cid=c['candidate_id'];made=ts(c['created_at'])
    try:
     bar=(dt.datetime.strptime(c['bar_open'],'%Y.%m.%d %H:%M:%S')
          .replace(tzinfo=UTC)+dt.timedelta(minutes=5)).isoformat()
    except (TypeError,ValueError):
     skip('INVALID_SOURCE_SIGNAL_BAR');continue
    s=db.execute('''select score_created_utc,source_sample_utc,economic_model_built_utc,
       economic_model_sha256,market_source_sha256,features_sha256,
       expected_net_per_lot,estimated_roundtrip_cost_per_lot
       from pre_entry_scores where account=? and bar_closed_utc=? and side=?''',
       (account,bar,c['direction'])).fetchone()
    if not s:skip('NO_FROZEN_SCORE_FOR_EXACT_SIGNAL_BAR');continue
    score_at,sample_at,built,modelsha,marketsha,featuresha,pred,cost=s
    if not(ts(sample_at)<=ts(score_at)<made
           and ts(built)<ts(score_at) and ts(bar)<=ts(sample_at)
           and made-ts(score_at)<=360):
     skip('PREDICTION_NOT_PROVEN_PREORDER');continue
    replay=db.execute('''select audit_created_utc,model_sha256,
       market_source_sha256,features_sha256,canonical_49_vector_json,
       model_coefficients_json from preentry_frozen_audit
       where account=? and bar_closed_utc=? and side=?''',
       (account,bar,c['direction'])).fetchone()
    if not replay or not (ts(replay[0])<made and replay[1]==modelsha
        and replay[2]==marketsha and replay[3]==featuresha):
     skip('NO_VERIFIABLE_ORIGINAL_49_FEATURE_MODEL_SNAPSHOT');continue
    vec=json.loads(replay[4]);frozen_model=json.loads(replay[5])
    check=source()
    if (len(vec)!=49 or abs(check.prediction(frozen_model,vec)-pred)>1e-6):
     skip('FROZEN_COEFFICIENTS_DO_NOT_REPLAY_PREDICTION');continue
    receipt=c['received_at']
    if receipt and ts(receipt)<=ts(score_at):
     skip('PREDICTION_NOT_BEFORE_BROKER_RECEIPT');continue
    lots=float(c['volume']);risk=float(c['stop_risk_usd'])
    if not(all(map(math.isfinite,(lots,risk,pred))) and lots>0 and risk>0):
     skip('CANDIDATE_NOT_BROKER_SIZED');continue
    existing=db.execute('''select closed_verified,native_costs_verified
       from preentry_outcomes where account=? and candidate_id=?''',
       (account,cid)).fetchone()
    if existing is None:
     db.execute('''insert into preentry_outcomes(account,candidate_id,
       candidate_created_utc,bar_closed_utc,score_created_utc,source_sample_utc,
       model_built_utc,economic_model_sha256,market_source_sha256,features_sha256,
       side,expected_net_per_lot,estimated_cost_per_lot,proposed_volume,
       predicted_net_usd,proposed_stop_risk_usd,receipt_utc,position_id)
       values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
       (account,cid,c['created_at'],bar,score_at,sample_at,built,
        modelsha,marketsha,featuresha,c['direction'],pred,cost,lots,pred*lots,
        risk,receipt,str(c['native_position_ticket']) if c['native_position_ticket'] else None))
     inserted+=1
    if existing and existing[0] and existing[1]:continue
    pos=str(c['native_position_ticket'] or '')
    if not pos or pos=='0' or not receipt:continue
    if not str(c['mt5_login']).endswith(account) or        c['reconciled_state'] not in ('PROTECTED','CLOSED'):
     skip('NO_ACCOUNT_BOUND_BROKER_ACK');continue
    row=closes.get(pos)
    if row is None:continue
    if row['symbol']!=c['symbol'] or row['direction']!=c['direction'] or        abs(float(row['lots'])-lots)>1e-5:
     skip('CLOSED_BROKER_POSITION_MISMATCH');continue
    if not ts(score_at)<ts(row['entry_time'])<=ts(row['exit_time']):
     skip('NATIVE_ENTRY_PREDATES_PREDICTION');continue
    net=float(row['pnl'])
    if not math.isfinite(net):skip('BROKER_NET_INVALID');continue
    fee=native_fees(ledger,owner,account,row)
    if existing and existing[0]:
     if fee:
      db.execute('''update preentry_outcomes set actual_gross_usd=?,
         commission_usd=?,fee_usd=?,swap_usd=?,native_costs_verified=1,
         native_exit_reason=?,sl_exit=?,tp_exit=?
         where account=? and candidate_id=? and closed_verified=1
         and native_costs_verified=0''',
         (fee[0][2],fee[0][3],fee[0][4],fee[0][5],fee[1],
          fee[2],fee[3],account,cid))
      fees_added+=1
     continue
    db.execute('''update preentry_outcomes set receipt_utc=?,position_id=?,
      entry_utc=?,exit_utc=?,actual_lots=?,actual_net_usd=?,actual_gross_usd=?,
      commission_usd=?,fee_usd=?,swap_usd=?,native_costs_verified=?,
      native_exit_reason=?,sl_exit=?,tp_exit=?,closed_verified=1
      where account=? and candidate_id=? and closed_verified=0''',
      (receipt,pos,row['entry_time'],row['exit_time'],float(row['lots']),net,
       fee[0][2] if fee else None,fee[0][3] if fee else None,
       fee[0][4] if fee else None,fee[0][5] if fee else None,
       int(fee is not None),fee[1] if fee else None,
       fee[2] if fee else None,fee[3] if fee else None,account,cid))
    updated+=1
  db.commit()
  positive,nonpositive=evaluate(db)
  total_replayproof=db.execute('select count(*) from preentry_frozen_audit').fetchone()[0]
  source_candidates={}
  for account in ACCOUNTS:
   if archive['accounts'].get(account,{}).get('status')=='NATIVE_DEALS_ARCHIVED':
    source_candidates.update({(account,c['candidate_id']):c
       for c in latest_candidates(account,start)})
  state_counts={}
  score_group_counts={'positive':{},'nonpositive':{}}
  acked_pending=0
  rejected_count=0
  for a,cid,est,closed in db.execute('''select account,candidate_id,
       expected_net_per_lot,closed_verified from preentry_outcomes'''):
   group='positive' if float(est)>0 else 'nonpositive'
   candidate=source_candidates.get((a,cid))
   if candidate is None:state='SOURCE_UNAVAILABLE'
   elif candidate['execution_state']=='REJECTED':
    state='BROKER_REJECTED_NOT_TRADED'
    rejected_count+=1
   elif (candidate['execution_state']=='ACK'
         and candidate.get('native_position_ticket')
         and candidate['reconciled_state'] in ('PROTECTED','CLOSED')):
    state='BROKER_NATIVE_PROTECTED_OR_CLOSED'
    if not closed:acked_pending+=1
   elif candidate['execution_state']=='ACK':state='ACK_NOT_YET_NATIVE_POSITION_VERIFIED'
   else:state='OTHER_NO_CONFIRMED_BROKER_FILL'
   state_counts[state]=state_counts.get(state,0)+1
   d=score_group_counts[group]
   d[state]=d.get(state,0)+1
  report=dict(schema='abutron.v9.preentry.brokernet.prospective.v1',
      observed_utc=iso(time.time()),research_start_utc=iso(start),
      immutable_replayable_preentry_scores=total_replayproof,
      exact_candle_broker_candidate_links=db.execute('select count(*) from preentry_outcomes').fetchone()[0],
      new_candidate_links=inserted,new_broker_closed_outcomes=updated,
      new_postclose_cost_reconciliations=fees_added,
      positive_forecast=positive,nonpositive_forecast=nonpositive,
      linked_candidate_execution_status=state_counts,
      candidate_status_by_forecast_sign=score_group_counts,
      native_protected_positions_awaiting_closed_evidence=acked_pending,
      broker_rejected_candidates_excluded_from_outcome_sample=rejected_count,
      pending_broker_closed=acked_pending,
      exclusions=skipped,
      native_source_status={a:archive['accounts'].get(a,{}).get('status','MISSING')
        for a in ACCOUNTS},
      model_promoted=False,live_changed=False,orders_submitted=0,
      outcome_proof='Score clock strictly before V9 candidate, account and exact M5 signal candle; native broker receipt and identical closed MT5 position; only verified actual net USD includes costs.',
      costs_and_exits='Actual commissions, fees, swap and SL/TP exits appear only when original MT5 deal breakdown independently reconciles; otherwise NULL.',
      no_counterfactual_profit_claim=True)
  tmp=OUT/('.preentry_proof.'+str(os.getpid())+'.tmp')
  with tmp.open('x') as f:
   os.fchmod(f.fileno(),0o600)
   json.dump(report,f,indent=2,sort_keys=True)
   f.flush();os.fsync(f.fileno())
  os.replace(tmp,OUT/'preentry_proof_latest.json')
  return report
 finally:
  if ledger is not None:ledger.close()
  db.close()
def main():
 p=argparse.ArgumentParser()
 g=p.add_mutually_exclusive_group(required=True)
 g.add_argument('--score',choices=ACCOUNTS)
 g.add_argument('--reconcile',action='store_true')
 a=p.parse_args();os.umask(0o077)
 print(json.dumps(score(a.score) if a.score else reconcile(),sort_keys=True))
if __name__=='__main__':main()
