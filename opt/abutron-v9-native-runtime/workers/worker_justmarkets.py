#!/usr/bin/python3
"""ABUTRON JustMarkets client MT5 worker, DEMO and LIVE, READ-ONLY (David Walker 10 Dec 2026, pt572u:
"1st complete just markets on the portals admin portal i have a live account for just market").
Isolated dynamic UID. Credentials arrive only via systemd's private credential mount (never argv/env/CRM/logs).
Check-in: the no-order script AbutronJustMarketsFeedV1 writes the heartbeat. TRADING (David Walker 10 Dec 2026 22:32 SAST "Yes, set up JustMarkets 3304
for bot trading"): only for a cid in /etc/abutron/justmarkets-live-trading.allow the worker also loads AbutronJustMarketsTraderV1 with
AllowLiveTrading=1; that EA still places NOTHING unless root's ABXVP_ENABLE_V1.txt exists (written by abutron-tg-copier only while the
portal switch is ON). Other cids keep AllowLiveTrading=0 and no EA.
Derived from worker_ultima_live.py (same update-handoff and heartbeat supervision)."""
import os,sys,json,subprocess,time,shutil,secrets,uuid,re
from pathlib import Path
SRC=Path("/opt/abutron/client-mt5-template-justmarkets")
WINE="/opt/abutron/apex-wine-source/bin/wine"
BROKER="JustMarkets"
SERVERS={"JustMarkets-Demo":"DEMO","JustMarkets-Demo2":"DEMO","JustMarkets-DEMO6":"DEMO",
 "JustMarkets-Live":"LIVE","JustMarkets-Live2":"LIVE","JustMarkets-Live3":"LIVE","JustMarkets-Live4":"LIVE",
 "JustMarkets-Live5":"LIVE","JustMarkets-Live6":"LIVE","JustMarkets-LIVE7":"LIVE"}
CODE="JUST_MARKETS"
# JustMarkets server names are CASE-SENSITIVE in MT5 ("JustMarkets-LIVE7", "JustMarkets-DEMO6"); map the old mixed-case spellings.
ALIAS={"JustMarkets-Live7":"JustMarkets-LIVE7","JustMarkets-Demo6":"JustMarkets-DEMO6"}
TRADER="AbutronJustMarketsTraderV1"
TRADE_ALLOW=Path("/etc/abutron/justmarkets-live-trading.allow")
def trade_allowed(cid):
 try:return cid in {x.strip() for x in TRADE_ALLOW.read_text().splitlines() if x.strip() and not x.startswith("#")}
 except OSError:return False
SNAP=None
EA="AbutronJustMarketsFeedV1"  # SCRIPT (no order functions); an EA does not run its timer with algo trading off (AllowLiveTrading=0)
def status(path,obj):
 if SNAP is not None and obj.get("status")=="CONNECTED":
  try:
   kv=dict(x.split("\t",1) for x in SNAP.read_text(errors="replace").replace("\r","").split("\n") if x.count("\t")==1)
   obj={**obj,"currency":kv.get("CURRENCY"),"balance":float(kv["BALANCE"]),"equity":float(kv["EQUITY"]),"cent_account":(kv.get("CURRENCY","").upper() in ("USC","EUC","GBC") or "CENT" in kv.get("CURRENCY","").upper())}
  except (OSError,KeyError,ValueError):pass
 tmp=path.with_suffix(".tmp")
 tmp.write_text(json.dumps(obj,separators=(",",":")))
 tmp.chmod(0o600);os.replace(tmp,path)
AUTH_FAIL=re.compile(r"authori[sz]ation on .* failed \((invalid|account disabled)",re.I)
def journal_text(journal,start):
 try:
  data=journal.read_bytes()
  tail=data[start:] if len(data)>start else b""
  return tail.decode("utf-16-le",errors="replace") if b"\x00" in tail[:80] else tail.decode("utf-8",errors="replace")
 except OSError:return ""
def main():
 if os.environ.get("ABUTRON_MT5_XVFB_CHILD")!="1":
  env=dict(os.environ);env["ABUTRON_MT5_XVFB_CHILD"]="1"
  cmd=["/usr/bin/xvfb-run","-a","-s","-screen 0 1280x800x24 -nolisten tcp","/usr/bin/python3","-B",os.path.abspath(__file__)]
  return subprocess.run(cmd,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=False).returncode
 if not os.environ.get("DISPLAY"):raise RuntimeError("Isolated MT5 X display missing")
 state=Path(os.environ["STATE_DIRECTORY"]);runtime=Path(os.environ["RUNTIME_DIRECTORY"])
 cred=Path(os.environ["CREDENTIALS_DIRECTORY"])/"mt5"
 if not cred.is_file():raise RuntimeError("Missing private systemd credential")
 doc=json.loads(cred.read_text())
 if set(doc)!={"id","broker","server","login","password","mode"}:raise RuntimeError("Invalid broker credential payload")
 cid=doc["id"];server=ALIAS.get(doc["server"],doc["server"]);login=str(doc["login"]);mode=doc["mode"]
 if len(cid)!=32 or doc["broker"]!=BROKER or SERVERS.get(server)!=mode:raise RuntimeError("Invalid broker identity")
 if not login.isdigit() or not str(doc["password"]):raise RuntimeError("Invalid MT5 credentials")
 terminal=state/"terminal";prefix=state/"wine";health=state/"worker-health.json"
 status(health,{"status":"STARTING","id":cid,"heartbeat_fresh":False})
 if terminal.exists():shutil.rmtree(terminal)
 shutil.copytree(SRC,terminal,symlinks=False)
 assert terminal.joinpath("terminal64.exe").is_file() and terminal.joinpath("Config/servers.dat").is_file()
 assert terminal.joinpath("MQL5","Scripts","ABUTRON",EA+".ex5").is_file()
 files=terminal/"MQL5"/"Files";files.mkdir(parents=True,exist_ok=True)
 nonce=secrets.token_hex(16);challenge_owner=str(uuid.uuid4())
 (files/"ABUTRON_MT5_CUSTOMER_CHALLENGE_V6.txt").write_text("\r\n".join(["ABUTRON_MT5_CUSTOMER_V6",nonce,challenge_owner,CODE,login,server,mode])+"\r\n")
 global SNAP;SNAP=files/"ABUTRON_JM_ACCOUNT_V1.txt"
 live=(mode=="LIVE" and trade_allowed(cid))
 if live:
  assert terminal.joinpath("MQL5","Experts","ABUTRON",TRADER+".ex5").is_file()
  (files/"ABXJM_TRADE_BIND_V1.txt").write_text("\r\n".join(["ABXJM_TRADE_BIND_V1",cid,login,server,"LIVE"])+"\r\n")
 auth=runtime/"auth.ini"
 auth.write_text("[Common]\r\nLogin="+login+"\r\nPassword="+doc["password"]+"\r\nServer="+server+"\r\nKeepPrivate=0\r\nProxyEnable=0\r\n"+
  "[Experts]\r\nEnabled=1\r\nAllowLiveTrading="+("1" if live else "0")+"\r\nAllowDllImport=0\r\n"+
  "[StartUp]\r\n"+("Expert=ABUTRON\\"+TRADER+"\r\n" if live else "")+"Script=ABUTRON\\"+EA+"\r\nSymbol=XAUUSD.c\r\nPeriod=M1\r\nShutdownTerminal=0\r\n")
 auth.chmod(0o600)
 doc["password"]=None
 env={**os.environ,"HOME":str(state),"WINEPREFIX":str(prefix),"WINEARCH":"win64","WINEDEBUG":"-all","WINEDLLOVERRIDES":"mscoree,mshtml="}
 args=[WINE,str(terminal/"terminal64.exe"),"/portable","/config:Z:"+str(auth).replace("/","\\")]
 heartbeat=files/("ABUTRON_SESSION_HEARTBEAT_V1_"+nonce+".txt")
 proof={"nonce":nonce,"proof_owner":challenge_owner,"broker":BROKER,"server":server,"mode":mode,"live_trading_allowed":live}
 expected=["ABUTRON_MT5_NATIVE_HEARTBEAT_V1",nonce,challenge_owner,CODE,server,mode,"CONNECTED","NO_ORDER_FUNCTIONS"]
 started=time.monotonic();was_connected=False;process=None
 journal=terminal/"logs"/(time.strftime("%Y%m%d")+".log")
 try:
  for attempt in range(3):
   previous_bytes=journal.stat().st_size if journal.is_file() else 0
   process=subprocess.Popen(args,env=env,cwd=str(state),stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
   while process.poll() is None:
    elapsed=time.monotonic()-started
    authenticated=False
    if heartbeat.is_file():
     try:lines=heartbeat.read_text(encoding="utf-8-sig").splitlines()
     except (OSError,UnicodeError):lines=[]
     try:fresh=time.time()-heartbeat.stat().st_mtime<13
     except OSError:fresh=False
     authenticated=bool(fresh and lines==expected)
    if authenticated:
     was_connected=True
     if auth.exists():auth.unlink()
     status(health,{**proof,"status":"CONNECTED","id":cid,"heartbeat_fresh":True,"verified_at":int(time.time())})
    elif was_connected:
     status(health,{**proof,"status":"BROKER_SESSION_LOST","id":cid,"heartbeat_fresh":False})
    elif AUTH_FAIL.search(journal_text(journal,previous_bytes)):
     status(health,{**proof,"status":"BROKER_AUTH_INVALID_ACCOUNT","id":cid,"heartbeat_fresh":False})
     return 3
    elif elapsed<240:
     status(health,{**proof,"status":"CONNECTING","id":cid,"heartbeat_fresh":False})
    else:
     status(health,{**proof,"status":"AUTH_TIMEOUT","id":cid,"heartbeat_fresh":False})
     return 2
    time.sleep(2)
   if process.returncode!=0 or was_connected or attempt==2 or time.monotonic()-started>220:break
   logtext=journal_text(journal,previous_bytes)
   if not ("LiveUpdate" in logtext and "/update" in logtext and "terminal64.exe" in logtext.lower()):break
   status(health,{**proof,"status":"CONNECTING","id":cid,"heartbeat_fresh":False,"restart_reason":"MT5_LIVE_UPDATE","attempt":attempt+1})
   time.sleep(5)
  status(health,{**proof,"status":"PROCESS_EXITED","id":cid,"heartbeat_fresh":False,"process_exit_code":process.returncode})
  return 1
 finally:
  auth.unlink(missing_ok=True)
  if process is not None and process.poll() is None:
   process.terminate()
   try:process.wait(timeout=7)
   except subprocess.TimeoutExpired:process.kill()
if __name__=="__main__":
 try:sys.exit(main() or 0)
 except Exception:
  print("ISOLATED_MT5_WORKER_FAILED",file=sys.stderr)
  sys.exit(1)
