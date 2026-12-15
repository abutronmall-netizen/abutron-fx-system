#!/usr/bin/python3
"""ABUTRON APEX AI + SMC / ICT forward-only evidence layer.
Strict non-executing: cannot place orders, set permissions or change MT5.
Never interprets research concurrence as permission for trade execution.
"""
import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import tempfile
import time

ACCOUNTS=Path('/var/lib/apex-signup/accounts.sqlite3')
OBSERVATIONS=Path('/var/lib/apex-smc-shadow/observations.sqlite3')
AI=Path('/var/lib/abutron-scanner-llm/latest.json')
FEEDS=Path('/var/lib/apex-client-feed')
PRIVATE=Path('/var/lib/private')
OUTPUT=Path('/var/lib/apex-ai-smc-evidence/prospective')
SYMBOLS=frozenset(
 ['Volatility '+x+' Index.0' for x in ('10','25','50','75','100')]+
 [a+' '+x+' Index.0' for a in ('Boom','Crash') for x in ('150','300','600','1000')])
ALLOWED_SMC=frozenset(('RESEARCH_CONFIRMED','RESEARCH_REJECTED'))

def timestamp(s):
 try:
  t=dt.datetime.fromisoformat(s.replace('Z','+00:00'))
  if t.tzinfo is None:return None
  return t.timestamp()
 except (ValueError,TypeError,AttributeError,OverflowError):return None

def load_json(p):
 try:
  if p.is_symlink() or not p.is_file() or p.stat().st_size>3_000_000:return {}
  z=json.loads(p.read_text())
  return z if isinstance(z,dict) else {}
 except (OSError,ValueError,UnicodeError):return {}

def ro(p):
 c=sqlite3.connect('file:'+str(p)+'?mode=ro',uri=True,timeout=8)
 c.execute('PRAGMA query_only=ON')
 return c

def decision(observation,review,now,feed_ok):
 h,sym,bar,baseline,smc,score,seen=observation
 verdict={'symbol':sym,'m5_bar_utc':bar,'side':baseline,
 'smc':smc,'score':score,'verdict':'HOLD_INSUFFICIENT_EVIDENCE',
 'reason':'NO_CURRENT_MATCHING_EVIDENCE','trade_authorized':False}
 if not feed_ok:
  verdict['reason']='BROKER_ACCOUNT_FEED_NOT_FRESH';return verdict
 if (sym not in SYMBOLS or baseline not in ('BUY','SELL') or
    not isinstance(bar,int) or bar%300 or bar<1 or not isinstance(score,int)):
  verdict['reason']='MALFORMED_SOURCE';return verdict
 s=timestamp(seen)
 if s is None or s<bar+300-20 or s>now+2 or now-s>210 or now<bar+300-20 or now>bar+900:
  verdict['reason']='STALE_OR_NONCAUSAL_SMC';return verdict
 if smc not in ALLOWED_SMC:
  verdict['reason']='NO_QUALIFIED_SMC_CLASSIFICATION';return verdict
 if smc=='RESEARCH_REJECTED':
  verdict['verdict']='WOULD_VETO_SMC'
  verdict['reason']='CURRENT_SMC_REJECTED'
  return verdict
 if review is None:
  verdict['reason']='NO_MATCHING_AI_REVIEW';return verdict
 if (review.get('symbol'),review.get('m5_bar_time'),review.get('scanner_proposal'))!=(sym,bar,baseline):
  verdict['reason']='AI_SIGNAL_MISMATCH';return verdict
 if review.get('evidence_status')!='MODEL_REVIEW_COMPLETED' or review.get('execution_authorized_by_llm') is not False:
  verdict['reason']='UNTRUSTED_AI_REVIEW';return verdict
 a=timestamp(review.get('reviewed_at_utc'))
 if a is None or a>now+2 or a<bar+300-20 or now-a>420 or a>bar+900:
  verdict['reason']='AI_REVIEW_NOT_CAUSALLY_CURRENT';return verdict
 if review.get('llm_direction') not in ('BUY','SELL','HOLD'):
  verdict['reason']='AI_DIRECTION_INVALID';return verdict
 if review['llm_direction']!=baseline:
  verdict['verdict']='WOULD_VETO_AI'
  verdict['reason']='AI_DIRECTION_DISAGREES'
 else:
  verdict['verdict']='RESEARCH_CONCORDANT_NOT_AUTHORIZED'
  verdict['reason']='SMC_AND_AI_CURRENT_AGREEMENT'
 return verdict

def collect(now=None,accounts_path=ACCOUNTS,observations_path=OBSERVATIONS,
            ai_path=AI,feeds_path=FEEDS,private_path=PRIVATE):
 now=time.time() if now is None else float(now)
 ai=load_json(ai_path)
 ai_valid=(ai.get('schema')=='abutron.scanner.llm.v1' and
   ai.get('order_execution_modified') is False and
   ai.get('status')=='MODEL_REVIEW_COMPLETED' and
   timestamp(ai.get('checked_at_utc')) is not None and
   0<=now-timestamp(ai.get('checked_at_utc'))<=420)
 reviews={}
 if ai_valid and isinstance(ai.get('reviews'),list):
  for r in ai['reviews']:
   if isinstance(r,dict) and isinstance(r.get('m5_bar_time'),int):
    reviews[(r.get('symbol'),r.get('m5_bar_time'),r.get('scanner_proposal'))]=r
 rows=[]
 with ro(accounts_path) as db:
  accounts=db.execute("""SELECT id,account_reference,broker_server,worker_binding,status
    FROM apex_mt5_connections WHERE broker='Deriv' AND environment='DEMO'""").fetchall()
 # A broker feed must be independently verified for every account.
 for cid,login,server,worker,status in accounts:
  if not isinstance(cid,str) or len(cid)!=32:continue
  h=hashlib.sha256(cid.encode('ascii')).hexdigest()[:24]
  permitted=(status=='CONNECTED' and server=='Deriv-Demo' and
             worker=='abutron-client-mt5-'+cid)
  feed=feeds_path/(cid+'.json')
  health=private_path/worker/'worker-health.json'
  native_ok=False
  if permitted:
   data=load_json(feed);who=load_json(health)
   try:
    native_ok=(data.get('broker_data_verified') is True and
       who.get('status')=='CONNECTED' and
       isinstance(who.get('nonce'),str) and len(who['nonce'])==32 and
       0<=now-feed.stat().st_mtime<=35)
   except OSError:native_ok=False
  with ro(observations_path) as db:
   latest=db.execute("""SELECT account_hash,symbol,m5_close,baseline,smc_status,score,observed_at_utc
     FROM observations WHERE account_hash=? AND baseline in ('BUY','SELL')
     AND m5_close>=? ORDER BY m5_close DESC LIMIT 80""",(h,int(now)-1500)).fetchall()
  for ob in latest:
   rev=reviews.get((ob[1],ob[2],ob[3]))
   result=decision(ob,rev,now,native_ok)
   result['account_hash']=h
   result['proof_time_utc']=dt.datetime.fromtimestamp(now,dt.timezone.utc).isoformat()
   result['ai_evidence_file_current']=bool(ai_valid)
   rows.append(result)
 return rows,len(accounts),ai_valid

def save(rows,account_count,ai_valid,output=OUTPUT,now=None):
 now=time.time() if now is None else float(now)
 from collections import Counter
 counter=Counter(x['verdict'] for x in rows)
 doc={'schema':'abutron.apex.ai_smc_ict.prospective_evidence.v1',
  'generated_at_utc':dt.datetime.fromtimestamp(now,dt.timezone.utc).isoformat(),
  'execution_authority':'NONE',
  'can_submit_orders':False,'account_controls_modified':False,
  'broker_account_count':account_count,'fresh_ai_report':bool(ai_valid),
  'research_candidate_rows':len(rows),
  'decisions':dict(counter),'observations':rows,
  'next_gate':'NO_EXECUTION_PROMOTION_WITHOUT_FORWARD_VALIDATION_AND_BROKER_HISTORY'}
 out=Path(output)
 out.mkdir(mode=0o700,parents=True,exist_ok=True)
 os.chmod(out,0o700)
 # Append the earliest observed state transition for each account/candle/side.
 # Research evidence only: this journal is not an order or authorization API.
 archive=out/'first_seen.sqlite3'
 with sqlite3.connect(str(archive),timeout=12) as db:
  db.execute('PRAGMA busy_timeout=12000')
  db.execute('''CREATE TABLE IF NOT EXISTS decision_first_seen(
   account_hash TEXT NOT NULL,symbol TEXT NOT NULL,m5_bar_utc INTEGER NOT NULL,
   side TEXT NOT NULL,verdict TEXT NOT NULL,reason TEXT NOT NULL,
   smc TEXT NOT NULL,ai_report_current INTEGER NOT NULL,
   first_seen_utc TEXT NOT NULL,
   PRIMARY KEY(account_hash,symbol,m5_bar_utc,side,verdict))''')
  db.executemany('''INSERT OR IGNORE INTO decision_first_seen
    VALUES(?,?,?,?,?,?,?,?,?)''',[
   (r['account_hash'],r['symbol'],r['m5_bar_utc'],r['side'],
    r['verdict'],r['reason'],r['smc'],int(r['ai_evidence_file_current']),
    r['proof_time_utc']) for r in rows])
  db.commit()
  doc['durable_first_seen_records']=db.execute('SELECT COUNT(*) FROM decision_first_seen').fetchone()[0]
 os.chmod(archive,0o600)
 fd,tmp=tempfile.mkstemp(prefix='.prospective-',dir=str(out))
 try:
  with os.fdopen(fd,'w') as f:
   json.dump(doc,f,indent=2,sort_keys=True,allow_nan=False)
   f.flush();os.fsync(f.fileno())
  os.chmod(tmp,0o600);os.replace(tmp,out/'latest.json')
 finally:
  if os.path.exists(tmp):os.unlink(tmp)
 return {k:v for k,v in doc.items() if k!='observations'}

def main():
 if os.geteuid()!=0:raise RuntimeError('ROOT_REQUIRED_FOR_READONLY_BROKER_PROOFS')
 rows,n,ai=collect()
 print(json.dumps(save(rows,n,ai),sort_keys=True))
if __name__=='__main__':main()
