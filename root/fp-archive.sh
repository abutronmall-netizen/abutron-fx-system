set -uo pipefail
TS=$(date -u +%Y%m%dT%H%M%SZ); A=/root/archive/fp-markets-$TS; mkdir -p $A; echo $A > /root/archive/LATEST-fp-markets
declare -A CID=([0512]=35b81a287b6a030f2f46ff426b135e6c [1636]=80cf848587fcec6311dd93560c1c46c6 [1622]=14eef404262094655b2040c8ced86a53 [2582]=6c396441ac5d4b76b2f1ffaf2951beb3 [9392]=e905f3da0c2143b13f94efc08f46d0e3 [6310]=f51853fc9cb1b35e87fe9bc1d3c45ac8)
CID[0322]=$(basename $(ls -d /var/lib/private/abutron-client-mt5-cfb6c*d387a0c174201d82e927) | sed 's/abutron-client-mt5-//')
CID[5176]=$(basename $(ls -d /var/lib/private/abutron-client-mt5-9928f*f81c2f00d1e86aaa3d5) | sed 's/abutron-client-mt5-//')
CID[5274]=$(basename $(ls -d /var/lib/private/abutron-client-mt5-457d7f5c08f0d6825fe84a*ee) | sed 's/abutron-client-mt5-//')
for a in "${!CID[@]}"; do echo "$a ${CID[$a]}"; done > $A/cid-map.txt
for a in "${!CID[@]}"; do
  c=${CID[$a]}; T=/var/lib/private/abutron-client-mt5-$c/terminal; D=$A/$a; mkdir -p $D/mt5-files $D/mt5-logs-utf8
  cp -a $T/MQL5/Files/ABUTRON_FP_ACCOUNT_HISTORY_*.txt $T/MQL5/Files/ABUTRON_FP_COST*.json $T/MQL5/Files/ABUTRON_FP_POSITION_STOP_RISK*.txt $D/mt5-files/ 2>/dev/null
  tar -C $T/MQL5 --exclude='Files/ABUTRON_ACTIVATION_SECRET.txt' --exclude='Files/*BARS*' --exclude='Files/*M1TV*' --exclude='Files/*CATALOG*' --exclude='Files/*QUOTES*' -cf - Files 2>/dev/null | zstd -q -T2 -3 -o $D/mt5-files-evidence.tar.zst &
  tar -C $T -cf $D/mt5-raw-logs.tar logs MQL5/Logs 2>/dev/null
  for f in $T/logs/*.log $T/MQL5/Logs/*.log; do [ -f "$f" ] || continue; sub=$(basename $(dirname $f)); iconv -f utf-16 -t utf-8 "$f" > $D/mt5-logs-utf8/$sub-$(basename $f) 2>/dev/null || true; done
  grep -hE "deal #|order #|position #" $D/mt5-logs-utf8/*.log 2>/dev/null > $D/mt5-log-deal-lines.txt || true
done
wait
for a in 0512 1622 1636 2582; do tar -C /var/lib -cf - abutron-v9-production-fp-$a abutron-apex11-fp-$a 2>/dev/null | zstd -q -T2 -3 -o $A/$a/v9-production-and-apex11.tar.zst; cp -a /var/lib/abutron-v9-production-fp-$a/ledger.sqlite $A/$a/ledger.sqlite; done
for a in 0322 5176 5274 6310 9392; do cp -a /var/lib/abutron-fp$a-live-history-observer $A/$a/live-history-observer; done
tar -C /var/lib -cf - abutron-v9-live-fp-5274 abutron-fp9392-live-fullrange-proof abutron-fp-execution apex-fp-execution abutron-fp-v9-phone-alert 2>/dev/null | zstd -q -T2 -o $A/5274/misc-fp-live-state.tar.zst
mkdir -p $A/copier; cp -a /var/lib/abutron-tg/. $A/copier/
mkdir -p $A/crm; python3 - "$A" <<'PY'
import sqlite3,json,sys,os
A=sys.argv[1]
src=sqlite3.connect("file:/var/lib/apex-signup/accounts.sqlite3?mode=ro",uri=True)
dst=sqlite3.connect(A+"/crm/accounts.sqlite3.snapshot"); src.backup(dst); dst.close(); os.chmod(A+"/crm/accounts.sqlite3.snapshot",0o600)
ids=[r[0] for r in src.execute("select id from apex_mt5_connections where broker like 'FP%' or broker like 'Deriv%'")]
out={}
def rows(q,args=()):
    cur=src.execute(q,args); cols=[d[0] for d in cur.description]; return [dict(zip(cols,r)) for r in cur]
q="select m.id,m.broker,m.environment,substr(m.account_reference,-4) acct_last4,m.broker_server,m.status,m.worker_binding,m.created_at,m.updated_at,t.desired_enabled,t.effective_enabled,t.updated_at ctl_updated,t.last_error from apex_mt5_connections m left join apex_trade_controls t on t.connection_id=m.id where m.id in (%s)"%",".join("?"*len(ids))
out["connections"]=rows(q,ids)
for t in ["apex_trade_control_audit","apex_mt5_connection_events","abutron_v9_native_execution_receipts"]:
    cols=[r[1] for r in src.execute(f"pragma table_info({t})")]
    k="connection_id" if "connection_id" in cols else None
    out[t]=rows(f"select * from {t} where {k} in (%s)"%",".join("?"*len(ids)),ids) if k else {"note":"no connection_id col","cols":cols,"count":src.execute(f"select count(*) from {t}").fetchone()[0]}
json.dump(out,open(A+"/crm/fp-crm-export.json","w"),indent=1,default=str)
print("crm",{k:(len(v) if isinstance(v,list) else v) for k,v in out.items()})
PY
python3 - "$A" <<'PY'
import sys,glob,os,csv,json,datetime as dt,sqlite3
A=sys.argv[1]; stats={}
U=lambda t: dt.datetime.fromtimestamp(int(t),dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
for d in sorted(glob.glob(A+"/[0-9][0-9][0-9][0-9]")):
    a=os.path.basename(d); s={"account":a}
    for f in glob.glob(d+"/mt5-files/ABUTRON_FP_ACCOUNT_HISTORY_*.txt"):
        L=open(f,errors="replace").read().splitlines()
        hdr=L[:21]; deals=[x.split("\t") for x in L if x.startswith("D\t")]
        s.update(server=hdr[3],env=hdr[5],currency=hdr[8],balance=hdr[9],equity=hdr[10],hdr15_17=hdr[15:18])
        with open(d+"/deals-native.csv","w",newline="") as o:
            w=csv.writer(o); w.writerow(["deal","order","position","time_utc","type","entry","reason","symbol","volume","price","profit","commission","swap","fee"])
            for x in deals:
                y=x[1:]; y[3]=U(y[3]); w.writerow(y[:14])
        tr=[x for x in deals if x[5] in ("0","1")]; ts=[int(x[4]) for x in deals]
        s["native_deals"]=len(deals); s["trade_deals"]=len(tr); s["closing_deals"]=sum(1 for x in tr if x[6]=="1")
        s["first"]=U(min(ts)) if ts else None; s["last"]=U(max(ts)) if ts else None
        s["net_trading_pnl"]=round(sum(float(x[11])+float(x[12])+float(x[13])+float(x[14]) for x in tr),2)
        s["cash_flows"]=round(sum(float(x[11]) for x in deals if x[5] not in ("0","1")),2)
    if os.path.exists(d+"/ledger.sqlite"):
        c=sqlite3.connect(d+"/ledger.sqlite"); s["ledger_closed_deals"]=c.execute("select count(*),min(close_time_utc),max(close_time_utc),round(sum(deal_net),2) from closed_deals").fetchone()
    ob=d+"/live-history-observer/observations.sqlite3"
    if os.path.exists(ob):
        c=sqlite3.connect(ob); s["observer_rows"]=c.execute("select count(*),min(broker_utc),max(broker_utc),max(open_positions),max(pending_orders),max(trade_deals_in_90d) from immutable_observations").fetchone()
    s["log_deal_lines"]=sum(1 for _ in open(d+"/mt5-log-deal-lines.txt")) if os.path.exists(d+"/mt5-log-deal-lines.txt") else 0
    stats[a]=s
cp=A+"/copier"; acc={}
for fn in ["orders.jsonl","pnl.jsonl"]:
    for line in open(cp+"/"+fn,errors="replace"):
        try: j=json.loads(line)
        except: continue
        ac=str(j.get("acct") or j.get("account") or "?"); acc.setdefault(fn,{}); acc[fn][ac]=acc[fn].get(ac,0)+1
json.dump({"accounts":stats,"copier_counts":acc},open(A+"/stats.json","w"),indent=1,default=str)
print(json.dumps({"accounts":stats,"copier_counts":acc},default=str))
PY
(cd $A && find . -type f ! -name SHA256SUMS -print0 | xargs -0 sha256sum > SHA256SUMS); chmod -R go-rwx $A
du -sh $A; echo DONE $A
