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
 'FP Markets':('FPMarketsSC-Demo','EURUSD.r','AbutronOptionCIsolatedFPV121.ex5',
     'ffb79c5e931e04fbec560f06a79f679987aa51916ada086c5ae12157545063ab'),
 'Deriv':('Deriv-Demo','Volatility 75 Index.0','AbutronOptionCIsolatedDerivV121.ex5',
     '86729a0146ca9ad89e2eeacf9814c1dd3c520cad541f1f6754f071da46b033ef')
}
FP_SERVERS=Path('/opt/abutron/fpmarkets-sc-servers-v1.dat')
FP_SERVERS_HASH='<REDACTED>'
LOG_PAT=re.compile(r'ABUTRON_OPTIONC_(READONLY_PROBE|DEMO_PROBE_HOLD):?[^\r\n]{0,900}')
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def status_file(p,d):
 temp=p.with_suffix('.tmp')
 temp.write_text(json.dumps(d,sort_keys=True,indent=2)+'\n')
 temp.chmod(0o600);os.replace(temp,p)
def native_proof_read(root):
 p=root/'MQL5'/'Files'/'OPTIONC_NATIVE_PROOF_V121.txt'
 if not p.is_file() or p.is_symlink() or p.stat().st_size>4000:return None
 try:
  lines=p.read_text(encoding='utf-8-sig').splitlines()
  if len(lines)!=15 or lines[0]!='OPTIONC_NATIVE_RISK_PROOF_V121':return None
  status=lines[1]
  if not status.startswith(('HOLD_','BROKER_NATIVE_CHECK_PASS')):return None
  when=int(lines[3])
  if not -5<=time.time()-when<=120:return None
  labels=('equity','budget','native_open_risk','lots','entry','stop','target',
          'gross_stop','gross_tp','margin')
  floats={}
  for key,val in zip(labels,lines[4:14]):
   n=float(val)
   if not __import__('math').isfinite(n) or n<0:return None
   floats[key]=round(n,8)
  check=int(lines[14])
  return {'status':status,'symbol':lines[2],**floats,'check_retcode':check,
          'native_proof_sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
 except (ValueError,UnicodeError,OSError):return None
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
   observed=native_proof_read(terminal)
   if observed:break
   time.sleep(2)
  if not observed:
   report.update(status='HOLD_NATIVE_SCRIPT_NO_RESULT_IN_TIME',
                 native_broker_calculation_verified=False)
  else:
   symbol_expected=BROKERS[broker][1]
   verified=(observed.get('status')=='BROKER_NATIVE_CHECK_PASS' and
             observed.get('symbol')==symbol_expected and
             observed.get('check_retcode') in (0,10009) and
             observed['equity']>0 and observed['lots']>0 and
             observed['gross_stop']>0 and
             observed['gross_stop']<=observed['budget']*0.85+0.02)
   report.update(
     status=('BROKER_NATIVE_READONLY_CALC_OBSERVED' if verified
              else 'HOLD_BROKER_NATIVE_PROBE'),
     native_broker_calculation_verified=bool(verified),
     proof=observed)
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
