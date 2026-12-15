#!/bin/bash
python3 - <<'P'
import sqlite3,hashlib,os,time,glob
C={"0512":"35b81a287b6a030f2f46ff426b135e6c","1622":"14eef404262094655b2040c8ced86a53","1636":"80cf848587fcec6311dd93560c1c46c6","2582":"6c396441ac5d4b76b2f1ffaf2951beb3"}
db=sqlite3.connect("file:/var/lib/apex-signup/accounts.sqlite3?mode=ro",uri=True)
for a,c in C.items():
    st=db.execute("select status from apex_mt5_connections where id=?",(c,)).fetchone()[0]
    d,e=db.execute("select desired_enabled,effective_enabled from apex_trade_controls where connection_id=?",(c,)).fetchone()
    ea=f"/var/lib/private/abutron-client-mt5-{c}/terminal/MQL5/Experts/ABUTRON/ApexNativeWriter.ex5"
    sha=hashlib.sha256(open(ea,'rb').read()).hexdigest()[:8]
    fd=f"/var/lib/private/abutron-client-mt5-{c}/terminal/MQL5/Files"
    sr=glob.glob(fd+"/ABUTRON_FP_POSITION_STOP_RISK_V1_*.txt")
    pos="?"
    if sr:
        l=open(sr[0],encoding="utf-8-sig").read().splitlines(); pos=f"{l[6]}/{l[7]} age={time.time()-os.path.getmtime(sr[0]):.0f}s"
    print(a,st,f"desired={d} effective={e}","ea="+sha,"pos/ord="+pos)
P
for u in fp-demo-native-activation-ack fp-demo-native-activation-ack-1622 fp-demo-native-activation-ack-1636 fp-demo-native-activation-ack-2582; do
 echo "$u: $(systemctl show $u -p Result -p ExecMainStatus -p ExecMainExitTimestamp --value | tr '\n' ' ')"; done
for a in 0512 1622 1636 2582; do
 echo "prod-$a: $(systemctl show abutron-v9-production-fp-$a -p ActiveState -p Result -p ExecMainExitTimestamp --value | tr '\n' ' ') $(journalctl -u abutron-v9-production-fp-$a --since -6min -o cat --no-pager 2>/dev/null | grep -oE '"status": ?"[A-Z_0-9]+"|"reason[a-z_]*": ?"[A-Za-z_0-9:]+"' | tail -2 | tr '\n' ' ')"; done
