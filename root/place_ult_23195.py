import os, sys, time, asyncio, json
for f in ("/etc/abutron/tg-copier.env",):
    for l in open(f):
        l=l.strip()
        if l and not l.startswith("#") and "=" in l:
            k,v=l.split("=",1); os.environ.setdefault(k.strip(), v.strip().strip('"'))
sys.path.insert(0,"/opt/abutron-tg")
import copier as C
acct="ULTIMA"
assert C.acct_switch(acct) if hasattr(C,"acct_switch") else True
print("killed", C.killed(acct))
login=C.crm_login(acct)
print("login_ok", bool(login))
vp=C.read_vp(acct)
try: print("bid/ask", vp.get("bid"), vp.get("ask"), "orders", len(vp.get("orders",[])), "pos", len(vp.get("positions",[])))
except Exception as e: print("vp", type(vp), e)
tag=getattr(C,"FXTV_TAGS",["A"])[0]
async def go():
    rid,ack=await C.send(acct, login, "OPEN", "XAUUSD", "SELL", "LIMIT", 3778.0, 3798.0, 3760.0, "0", int(time.time())+C.PEND_SEC, tag, "fxtv_vip3:23195", lot=0.01)
    print("LIMIT", ack)
    if not ack or ack.get("status")!="PLACED":
        rid,ack=await C.send(acct, login, "OPEN", "XAUUSD", "SELL", "MARKET", 0.0, 3798.0, 3760.0, "0", int(time.time())+C.PEND_SEC, tag, "fxtv_vip3:23195", lot=0.01)
        print("MARKET", ack)
asyncio.run(go())
