#!/usr/bin/python3
"""Isolated FP/Deriv DEMO MT5 read-only native risk proof.
Separate Wine prefix, separate MT5 binary/data, zero order methods.
Uses systemd LoadCredentialEncrypted without printing or persisting login details.
Not a trading worker. Does not replace any existing EA or trading service.
"""
from pathlib import Path
import os,sys,json,subprocess,shutil,time,re,hashlib,datetime
SRC=Path('/opt/abutron/client-mt5-template-v3')
BIN=Path('/opt/apex-client-mt5/optionc-native-proof')
WINE='/opt/abutron/apex-wine-source/bin/wine'
BROKERS={
 'FP Markets':('FPMarketsSC-Demo','EURUSD.r','AbutronOptionCIsolatedFPV120.ex5',
     '9c47b4388db487a35e11ff0ad821a34b317c7d2a9a826900a06b1b009d84f7c6'),
 'Deriv':('Deriv-Demo','Volatility 75 Index.0','AbutronOptionCIsolatedDerivV120.ex5',
     '50cf4e264bfc57fc94db5f464dd7053b6bec30aa15535e8625920673bd52f01d')
}
FP_SERVERS=Path('/opt/abutron/fpmarkets-sc-servers-v1.dat')
FP_SERVERS_HASH='<REDACTED>'
LOG_PAT=re.compile(r'ABUTRON_OPTIONC_(READONLY_PROBE|DEMO_PROBE_HOLD):?[^\r\n]{0,900}')
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def status_file(p,d):
 temp=p.with_suffix('.tmp')
 temp.write_text(json.dumps(d,sort_keys=True,indent=2)+'\n')
 temp.chmod(0o600);os.replace(temp,p)
def log_extract(root):
 directory=root/'logs'
 if not directory.is_dir():return None
 for p in sorted(directory.glob('*.log'),reverse=True)[:2]:
  if p.stat().st_size>5_000_000:continue
  raw=p.read_bytes()[-250_000:]
  if b'\x00' in raw[:200]:s=raw.decode('utf-16-le',errors='replace')
  else:s=raw.decode('utf-8',errors='replace')
  found=LOG_PAT.findall(s)
  m=list(LOG_PAT.finditer(s))
  if m:return m[-1].group(0)
 return None
def main():
 state=Path(os.environ['STATE_DIRECTORY'])
 runtime=Path(os.environ['RUNTIME_DIRECTORY'])
 cred=Path(os.environ['CREDENTIALS_DIRECTORY'])/'mt5'
 assert cred.is_file() and state.is_dir() and runtime.is_dir()
 data=json.loads(cred.read_text())
 assert set(data)=={'id','broker','server','login','password','mode'}
 broker=data['broker']
 assert broker in BROKERS and data['mode']=='DEMO'
 server,symbol,binary,hash_value=BROKERS[broker]
 assert data['server']==server and str(data['login']).isdigit() and data['password']
 assert len(data['id'])==32 and all(x in '0123456789abcdef' for x in data['id'])
 assert SRC.is_dir() and (SRC/'terminal64.exe').is_file()
 trusted=BIN/binary
 assert trusted.is_file() and not trusted.is_symlink() and sha(trusted)==hash_value
 terminal=state/'terminal'
 prefix=state/'wine'
 if terminal.exists():shutil.rmtree(terminal)
 shutil.copytree(SRC,terminal,symlinks=False)
 # Never inherit live or historical account EAs / charts from a template.
 for folder in [terminal/'MQL5'/'Experts'/'ABUTRON',terminal/'Profiles'/'Charts',
                terminal/'MQL5'/'Profiles'/'Charts']:
  if folder.is_dir():shutil.rmtree(folder)
 (terminal/'MQL5'/'Experts'/'ABUTRON').mkdir(parents=True,exist_ok=True)
 dest=terminal/'MQL5'/'Scripts'/'ABUTRON'/binary
 dest.parent.mkdir(parents=True,exist_ok=True)
 shutil.copy2(trusted,dest)
 assert sha(dest)==hash_value
 if broker=='FP Markets':
  assert sha(FP_SERVERS)==FP_SERVERS_HASH
  (terminal/'Config').mkdir(parents=True,exist_ok=True)
  shutil.copy2(FP_SERVERS,terminal/'Config'/'servers.dat')
 auth=runtime/'native_probe_auth.ini'
 # Native MT5 Script in a freshly provisioned terminal. No EA / no order router.
 text=('[Common]\r\nLogin='+str(data['login'])+'\r\nPassword='<REDACTED>'password'])+
   '\r\nServer='+server+'\r\nKeepPrivate=0\r\nProxyEnable=0\r\n'
   '[Experts]\r\nEnabled=1\r\nAllowLiveTrading=0\r\nAllowDllImport=0\r\n'
   '[StartUp]\r\nScript=ABUTRON\\'+binary[:-4]+'\r\n'
   'Symbol='+symbol+'\r\nPeriod=M5\r\nShutdownTerminal=1\r\n')
 auth.write_text(text);auth.chmod(0o600)
 data['password']=None
 env={**os.environ,'HOME':str(state),'WINEPREFIX':str(prefix),
      'WINEARCH':'win64','WINEDEBUG':'-all','WINEDLLOVERRIDES':'mscoree,mshtml='}
 winconfig='Z:'+str(auth).replace('/','\\')
 argv=[WINE,str(terminal/'terminal64.exe'),'/portable','/config:'+winconfig]
 p=None;report={'schema':'abutron.optionc.native_demo_readonly.v1','broker':broker,
               'account_suffix':data['id'][-5:],
               'source_binary_sha256':hash_value,
               'risk_percent':.10,'orders_submitted':0,
               'production_terminal_modified':False,
               'mode':'ISOLATED_DEMO_ONLY'}
 try:
  p=subprocess.Popen(argv,env=env,cwd=str(state),stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
  deadline=time.monotonic()+175
  observed=None
  while time.monotonic()<deadline:
   observed=log_extract(terminal)
   if observed:break
   time.sleep(2)
  if not observed:
   report.update(status='HOLD_NATIVE_SCRIPT_NO_RESULT_IN_TIME',native_broker_calculation_verified=False)
  elif 'ABUTRON_OPTIONC_READONLY_PROBE ' in observed:
   # Log is broker-native; still inspect and bind exact account/proposal separately.
   result=observed.split('ABUTRON_OPTIONC_READONLY_PROBE ',1)[-1]
   parsed={}
   for pair in result.split():
    if '=' not in pair:continue
    k,v=pair.split('=',1)
    if k in ('symbol','equity','budget','native_open_risk','lots','entry','stop','target',
             'gross_stop','gross_tp','margin','native_check','check_retcode'):
     parsed[k]=v
   report.update(status='BROKER_NATIVE_READONLY_CALC_OBSERVED',
                 native_broker_calculation_verified=True,
                 account_proven_by_broker_login=True,proof=parsed)
  else:
   report.update(status='HOLD_BROKER_NATIVE_PROBE',
                 native_broker_calculation_verified=False,
                 hold_reason=observed.split('ABUTRON_OPTIONC_DEMO_PROBE_HOLD:',1)[-1].strip()[:90])
 finally:
  auth.unlink(missing_ok=True)
  if p and p.poll() is None:
   p.terminate()
   try:p.wait(timeout=8)
   except subprocess.TimeoutExpired:p.kill()
  status_file(state/'probe_result.json',report)
 print('ISOLATED_OPTIONC_NATIVE_READONLY_RESULT',broker,report['status'],
       'ACCOUNT_SUFFIX',report['account_suffix'],
       'ORDERS',0,flush=True)
 return 0
if __name__=='__main__':
 try:sys.exit(main())
 except Exception as ex:
  print('ISOLATED_OPTIONC_NATIVE_WORKER_HOLD',type(ex).__name__,flush=True)
  sys.exit(2)
