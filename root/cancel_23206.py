import os, sys, time, asyncio, json
for l in open("/etc/abutron/tg-copier.env"):
    l=l.strip()
    if l and not l.startswith("#") and "=" in l:
        k,v=l.split("=",1); os.environ.setdefault(k.strip(), v.strip().strip(chr(34)))
sys.path.insert(0,"/opt/abutron-tg")
import copier as C
reqs={}; tk={}
for l in open("/var/lib/abutron-tg/orders.jsonl"):
    if "fxtv_vip3:23206" not in l: continue
    d=json.loads(l)
    if d.get("kind")=="REQUEST" and d.get("action")=="OPEN": reqs[d["acct"]]=d
    if d.get("kind")=="ACK" and d.get("status")=="PLACED": tk[d["acct"]]=(d["order"], d.get("tag","A"))
async def go():
    for acct,(t,tag) in tk.items():
        vp=C.read_vp(acct) or {}
        ords=[str(o.get("ticket")) for o in vp.get("orders",[])]
        pend = t in ords
        print(acct, "pending", pend, "orders", len(ords), "pos", len(vp.get("positions",[])))
        if not pend: continue
        login=C.crm_login(acct)
        rid,ack=await C.send(acct, login, "CANCEL", reqs[acct]["sym"], ticket=t, tag=tag, sid="fxtv_vip3:23206")
        print(acct, "CANCEL", (ack or {}).get("status"), (ack or {}).get("reason"))
asyncio.run(go())
