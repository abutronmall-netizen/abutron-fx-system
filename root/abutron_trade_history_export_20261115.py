import os,glob,time,json,csv,gzip,io,hashlib,collections,datetime,math
from pathlib import Path
BASE=Path('/tmp/abutron-trade-history-20261115')
UTC=datetime.timezone.utc
NOW=int(time.time())
def iso(t):
 return datetime.datetime.fromtimestamp(int(t),UTC).isoformat().replace('+00:00','Z')
def sha(p):
 h=hashlib.sha256()
 with open(p,'rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
 return h.hexdigest()
def csv_gz(path,fields,records):
 path.parent.mkdir(parents=True,exist_ok=True)
 with open(path,'wb') as f:
  with gzip.GzipFile(fileobj=f,filename='',mode='wb',compresslevel=9,mtime=0) as z:
   with io.TextIOWrapper(z,encoding='utf-8',newline='') as text:
    w=csv.DictWriter(text,fieldnames=fields,lineterminator='\n',extrasaction='ignore')
    w.writeheader()
    for r in records:w.writerow(r)
def js(path,obj):
 path.parent.mkdir(parents=True,exist_ok=True)
 path.write_text(json.dumps(obj,indent=2,sort_keys=True,ensure_ascii=False)+'\n')
def fresh_files(paths):
 return sorted([p for p in paths if os.path.isfile(p)],key=os.path.getmtime,reverse=True)
D_FIELDS=['ticket','position_id','order_id','time_utc','deal_type_code','entry_code','reason_code','magic','symbol','volume','price','profit','commission','fee','swap','net_cashflow']
F_FIELDS=['ticket','order_id','position_id','time_utc','broker_time_raw','deal_type_code','entry_code','reason_code','symbol','volume','price','profit','commission','fee','swap','net_cashflow']
P_FIELDS=['ticket','symbol','side_code','volume','open_price','current_price','stop_loss','take_profit','floating_profit','swap','opened_broker_time_raw','updated_broker_time_raw','snapshot_utc']
result={'schema':'abutron-broker-native-trade-history-v1','generated_at_utc':iso(NOW),'scope':'Read-only native MT5 export snapshots and historical archived terminal exports. NOT a statement of complete lifetime account history.','security':'Private GitHub repository branch only; broker prices, volumes, trade cashflow and opaque tickets; no trade execution, credentials, payment transactions, balances, fingerprints or client records.','accounts':[],'missing_native_export_accounts':[{'broker':'Deriv','account_suffix':'0178','reason':'retired; no recognized native deal export found during current audit'},{'broker':'FP Markets','account_suffix':'3492','reason':'retired; no recognized native account-history export found during current audit'}]}
# Deriv three independently exported MT5 readonly terminal accounts
for suffix in ('6207','7593','9244'):
 paths=fresh_files(glob.glob('/var/lib/private/abutron-native-readonly-mt5-'+suffix+'/terminal/MQL5/Files/ABUTRON_APEX_DEAL_HISTORY_V2_*.tsv'))
 dst=BASE/'Deriv'/('DEMO-'+suffix)
 values={};conflict=0;skipped=0;readable=0;last_stamp=None;last_source=None;last_mod=None
 for p in paths:
  lines=Path(p).read_text(errors='replace').splitlines()
  if len(lines)<7 or lines[0]!='ABUTRON_APEX_DEAL_HISTORY_V2' or lines[3]!='Deriv-Demo' or lines[5]!='DEMO' or lines[6].split('\t')!=['ticket','position_id','order_id','time_utc','type','entry','reason','magic','symbol','volume','price','profit','commission','fee','swap']:continue
  if not lines[2].endswith(suffix):continue
  try:stamp=int(lines[4])
  except:continue
  readable+=1
  if last_stamp is None:last_stamp=stamp;last_source=sha(p);last_mod=iso(os.stat(p).st_mtime)
  for line in lines[7:]:
   a=line.split('\t')
   if len(a)!=15:skipped+=1;continue
   try:
    if int(a[4]) not in (0,1):continue # Exclude transfers, balances and nontrading events
    ts=int(a[3]);ticket=a[0].strip()
    if not ticket.isdigit() or ts<1500000000 or ts>NOW+60 or not all(math.isfinite(float(q)) for q in a[9:15]):raise ValueError('invalid deal')
    r=dict(zip(D_FIELDS,a+['']))
    r['net_cashflow']=str(round(sum(float(q) for q in a[11:15]),8))
    if ticket in values:
     if any(values[ticket].get(k)!=r[k] for k in D_FIELDS):conflict+=1
    else:values[ticket]=r
   except:skipped+=1
 records=sorted(values.values(),key=lambda x:(int(x['time_utc']),int(x['ticket'])))
 csv_gz(dst/'deals.csv.gz',D_FIELDS,records)
 manifest={'broker':'Deriv','environment':'DEMO','account_suffix':suffix,'deals':len(records),'sources_examined':len(paths),'sources_readable':readable,'snapshot_generated_at_utc':iso(last_stamp) if last_stamp else None,'latest_native_file_modified_at_utc':last_mod,'latest_native_file_sha256':last_source,'earliest_deal_at_utc':iso(records[0]['time_utc']) if records else None,'latest_deal_at_utc':iso(records[-1]['time_utc']) if records else None,'conflicting_duplicate_tickets':conflict,'unreadable_rows':skipped,'history_completeness':'available native exports only; full lifetime coverage unverified','files':[{'file':'deals.csv.gz','rows':len(records),'sha256':sha(dst/'deals.csv.gz')}],'excluded':'Nontrading account events, payments, secrets and unrelated files'}
 js(dst/'MANIFEST.json',manifest);result['accounts'].append(manifest)
# FP Markets files: account data file header then P O D; collect deal history from all archived native exports
files=fresh_files(glob.glob('/var/lib/private/abutron-client-mt5-*/terminal*/MQL5/Files/ABUTRON_FP_ACCOUNT_HISTORY_V*.txt'))
group=collections.defaultdict(list)
for p in files:
 try:
  with open(p,errors='replace') as f:head=[f.readline().strip() for _ in range(20)]
  if head[0]!='ABUTRON_FP_ACCOUNT_HISTORY_V1' or not head[4].isdigit() or head[5] not in ('DEMO','LIVE'):continue
  group[(head[4],head[5])].append(p)
 except:pass
for (full,env),sources in sorted(group.items()):
 suffix=full[-4:];dest=BASE/'FP-Markets'/(env+'-'+suffix)
 trades={};position={};duplicate_conflicts=0;rejected=0;readable=0;last_mod=None;last_stamp=None;last_sha=None;event_count=0
 for p in sources: # newest first
  l=Path(p).read_text(errors='replace').splitlines()
  if len(l)<21 or l[0]!='ABUTRON_FP_ACCOUNT_HISTORY_V1' or l[4]!=full or l[5]!=env or l[19]!='BROKER_NATIVE_NO_ORDER_FUNCTIONS':continue
  try:
   counts=[int(x) for x in l[-1].split('\t')[1:]]
   if not l[-1].startswith('END\t') or len(counts)!=3 or sum(counts)!=len(l)-21:continue
   stmt=int(l[6])
  except:continue
  readable+=1
  if last_mod is None:
   last_mod=iso(os.stat(p).st_mtime);last_stamp=iso(stmt);last_sha=sha(p)
  for line in l[20:-1]:
   a=line.split('\t')
   try:
    if a[0]=='D' and len(a)==15:
     if int(a[5]) not in (0,1):
      event_count+=1;continue
     ticket=a[1];ts=int(a[4])-7200
     if not ticket.isdigit() or not 1500000000<=ts<=NOW+60 or not all(math.isfinite(float(x)) for x in a[9:]):raise ValueError('bad deal')
     row=dict(zip(F_FIELDS,[a[1],a[2],a[3],iso(ts),a[4],a[5],a[6],a[7],a[8]]+a[9:15]+[str(round(sum(float(x) for x in a[11:15]),8))]))
     if ticket in trades:
      if any(trades[ticket][k]!=row[k] for k in F_FIELDS):duplicate_conflicts+=1
     else:trades[ticket]=row
    elif a[0]=='P' and len(a)==13:
     if p!=sources[0]:continue
     if not a[1].isdigit() or not all(math.isfinite(float(x)) for x in a[4:11]):raise ValueError('bad pos')
     position[a[1]]=dict(zip(P_FIELDS,a[1:]+[iso(stmt)]))
    elif a[0] in ('O','P'):pass
    else:rejected+=1
   except:rejected+=1
 deal_rows=sorted(trades.values(),key=lambda x:(x['time_utc'],int(x['ticket'])))
 pos_rows=sorted(position.values(),key=lambda x:int(x['ticket']))
 csv_gz(dest/'deals.csv.gz',F_FIELDS,deal_rows)
 csv_gz(dest/'positions_snapshot.csv.gz',P_FIELDS,pos_rows)
 manifest={'broker':'FP Markets','environment':env,'account_suffix':suffix,'deals':len(deal_rows),'open_positions_in_latest_snapshot':len(pos_rows),'sources_examined':len(sources),'sources_readable':readable,'snapshot_generated_at_utc':last_stamp,'latest_native_file_modified_at_utc':last_mod,'latest_native_file_sha256':last_sha,'earliest_deal_at_utc':deal_rows[0]['time_utc'] if deal_rows else None,'latest_deal_at_utc':deal_rows[-1]['time_utc'] if deal_rows else None,'conflicting_duplicate_tickets':duplicate_conflicts,'unreadable_rows':rejected,'account_event_rows_excluded':event_count,'broker_time_to_utc_offset_seconds':7200,'history_completeness':'available selected-window native and archived exports; full lifetime coverage unverified','files':[{'file':'deals.csv.gz','rows':len(deal_rows),'sha256':sha(dest/'deals.csv.gz')},{'file':'positions_snapshot.csv.gz','rows':len(pos_rows),'sha256':sha(dest/'positions_snapshot.csv.gz')}],'excluded':'Nontrading account events, payments, balances, credentials, client records and broker identity fingerprints'}
 js(dest/'MANIFEST.json',manifest);result['accounts'].append(manifest)
result['total_trade_deals']=sum(a['deals'] for a in result['accounts'])
result['total_accounts_with_files']=len(result['accounts'])
js(BASE/'MANIFEST.json',result)
(BASE/'README.md').write_text('# ABUTRON FX — private broker trade-history archive\n\n**Private GitHub branch only.** Data was exported read-only from available Deriv and FP Markets MT5 native exports at the manifest timestamp. Per-account compressed CSV files contain trade-execution deals; FP Markets also has a latest available open-position snapshot, which is not execution history. Each broker/account has a SHA-256 file manifest.\n\nThe native history sources include selected export windows and older archived snapshots, not proof of complete lifetime trading history. Records are deduplicated by broker ticket and no claims are made about live position exposure or order execution. Missing retired accounts are documented, not reconnected. Nontrading financial account events, deposits, withdrawals, credentials, balances and account fingerprints are excluded. **Do not merge this branch into a public branch.**\n\nTo inspect: `gzip -dc Deriv/DEMO-6207/deals.csv.gz | head` (same pattern for other accounts).\n')
print(json.dumps({'generated_utc':iso(NOW),'total_accounts':len(result['accounts']),'total_trading_deals':result['total_trade_deals'],'files':sum(len(v['files'])+1 for v in result['accounts'])+2,'accounts':[{'broker':a['broker'],'account_suffix':a['account_suffix'],'env':a['environment'],'deals':a['deals'],'sources':a['sources_readable'],'latest_native':a['latest_native_file_modified_at_utc'],'conflicts':a['conflicting_duplicate_tickets'],'invalid_rows':a['unreadable_rows']} for a in result['accounts']],'missing':[x['broker']+' '+x['account_suffix'] for x in result['missing_native_export_accounts']],'all_files':[{'path':str(p.relative_to(BASE)),'bytes':p.stat().st_size,'git_sha':None,'sha256':sha(p)} for p in sorted(BASE.rglob('*')) if p.is_file()]},indent=2))
