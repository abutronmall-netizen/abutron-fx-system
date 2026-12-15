#!/usr/bin/python3
"""Dedicated authenticated Deriv DEMO 6207 MT5 evidence terminal; NO ORDER MODULES."""
from __future__ import annotations
import hashlib, json, os, secrets, shutil, subprocess, sys, time
from pathlib import Path

BASE=Path('/opt/abutron/client-mt5-template-v3-usd-50-100-canary-20261103')
BINARY=Path('/opt/abutron-research/native-evidence/read-only-sidecar/AbutronDerivReadOnlySidecarV1.ex5')
EXPECTED_SHA256='ce2427645705e05218b366e68b32d4ae1b397b0595c8a29a97ca669cb<num>'
WINE='/opt/abutron/apex-wine-source/bin/wine'
STATE_LABEL='abutron-native-readonly-mt5-6207'

def atomic_json(path:Path,data:dict):
    if path.is_symlink():raise ValueError('STATUS_SYMLINK_DENIED')
    tmp=path.with_name(path.name+'.tmp')
    with tmp.open('w') as f:
        json.dump(data,f,sort_keys=True,allow_nan=False)
        f.flush();os.fsync(f.fileno())
    tmp.chmod(0o600);tmp.replace(path)

def verify_binary():
    assert BINARY.is_file() and not BINARY.is_symlink()
    assert hashlib.sha256(BINARY.read_bytes()).hexdigest()==EXPECTED_SHA256

def active_terminal_in_cgroup(state):
    try:
        raw=Path('/proc/self/cgroup').read_text().splitlines()
        groups=[line.split('::',1)[1] for line in raw if line.startswith('0::')]
        if len(groups)!=1 or Path(groups[0]).name!=STATE_LABEL+'.service':
            return False
        cg=Path('/sys/fs/cgroup')/groups[0].lstrip('/')
        for pid in (cg/'cgroup.procs').read_text().splitlines():
            if not pid.isdigit() or int(pid)==os.getpid():continue
            cmd=Path('/proc')/pid/'cmdline'
            try:args=cmd.read_bytes().decode('utf-8',errors='replace').lower().replace('\\','/')
            except OSError:continue
            if (str(state/'terminal'/'terminal64.exe').lower() in args
                and '/terminal64.exe' in args):
                return True
    except OSError:pass
    return False

def verify_session(state,nonce,login):
    f=state/'terminal'/'MQL5'/'Files'/('ABUTRON_SIDECAR_STATUS_V1_'+nonce+'.txt')
    try:
        if f.is_symlink() or not f.is_file() or time.time()-f.stat().st_mtime>25:
            return None
        lines=f.read_text(encoding='utf-8-sig').splitlines()
        if (len(lines)!=12 or lines[:5]!=['ABUTRON_SIDECAR_STATUS_V1',nonce,login,'Deriv-Demo','DEMO']
            or lines[11]!='NO_ORDER_FUNCTIONS'):
            return None
        epoch=int(lines[5]);cycles=int(lines[6]);ticks=int(lines[7]);deals=int(lines[8])
        if not (0<=time.time()-epoch<30 and cycles>=1 and ticks>=0 and deals>=0):
            return None
        return dict(broker_status='AUTHENTICATED_READ_ONLY_DEMO',broker_checked_utc=epoch,
                    cycles=cycles,native_tick_rows=ticks,native_deal_export_count=deals,
                    history_export_epoch=int(lines[9]),errors=int(lines[10]))
    except (ValueError,OSError,UnicodeError):return None

def run():
    verify_binary()
    if os.environ.get('ABUTRON_SIDECAR_XVFB_CHILD') != '1':
        env={**os.environ,'ABUTRON_SIDECAR_XVFB_CHILD':'1'}
        return subprocess.run(['/usr/bin/xvfb-run','-a','-s',
           '-screen 0 1280x800x24 -nolisten tcp','/usr/bin/python3','-B',
           str(Path(__file__).resolve())],env=env,stdin=subprocess.DEVNULL,
           stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode
    state=Path(os.environ['STATE_DIRECTORY'])
    runtime=Path(os.environ['RUNTIME_DIRECTORY'])
    creds=Path(os.environ['CREDENTIALS_DIRECTORY'])/'mt5'
    if state.name!=STATE_LABEL or state.resolve()!=Path('/var/lib/private')/STATE_LABEL or not creds.is_file():
        raise RuntimeError('SIDECAR_PRIVATE_STATE_OR_CREDENTIAL_INVALID')
    doc=json.loads(creds.read_text())
    if set(doc)!={'id','broker','server','login','password','mode'}:
        raise ValueError('BROKER_CREDENTIAL_SCHEMA')
    if not (doc['id']=='d6fc2524ec373b8d1bc278a8be3ec635' and
        doc['broker']=='Deriv' and doc['server']=='Deriv-Demo' and
        doc['mode']=='DEMO' and str(doc['login']).endswith('6207') and
        str(doc['login']).isdigit() and doc['password']):
        raise RuntimeError('BROKER_DEMO_6207_IDENTITY_REFUSED')
    login=str(doc['login'])
    terminal=state/'terminal'
    prefix=state/'wine'
    health=state/'worker-health.json'
    if terminal.exists():
        if terminal.is_symlink() or not terminal.is_dir() or active_terminal_in_cgroup(state):
            raise RuntimeError('SIDECAR_REUSE_UNSAFE_TERMINAL_PRESENT')
        experts=terminal/'MQL5'/'Experts'/'ABUTRON'
        files=terminal/'MQL5'/'Files'
        oldbinary=experts/BINARY.name
        if (not oldbinary.is_file() or oldbinary.is_symlink() or
            hashlib.sha256(oldbinary.read_bytes()).hexdigest() not in
            ('<num>bed386e196b9b64bc76731f4cbf78fa30b<num>c3ae41cedfadee31',
             '3062f7ffae9372523902dee13b41144ebf3e<num>ad668d88388f36f37a32d',
             '62389f4a7f380d839bd1a39729a887465048bbc47958aba9187f2ede2e5c4e68',
             '680e5de8976c50d382d05f07b6eaf3c0e2f26e184302c68a11a850845c1d32f2',
             EXPECTED_SHA256)
            or set(p.name for p in experts.iterdir())!={BINARY.name} or
            not (terminal/'Config'/'servers.dat').is_file() or
            not (terminal/'terminal64.exe').is_file() or not files.is_dir()):
            raise RuntimeError('SIDECAR_REUSE_BYTECODE_OR_IDENTITY_UNVERIFIED')
    else:
        terminal.mkdir(mode=0o700)
        shutil.copy2(BASE/'terminal64.exe',terminal/'terminal64.exe')
        shutil.copytree(BASE/'Config',terminal/'Config',symlinks=False)
        if not (terminal/'Config'/'servers.dat').is_file():
            raise RuntimeError('MISSING_BROKER_SERVER_CATALOG')
        experts=terminal/'MQL5'/'Experts'/'ABUTRON'
        experts.mkdir(mode=0o700,parents=True)
        files=terminal/'MQL5'/'Files'
        files.mkdir(mode=0o700,parents=True)
    shutil.copyfile(BINARY,experts/BINARY.name)
    nonce=secrets.token_hex(16)
    marker=files/'ABUTRON_ISOLATED_READONLY_TERMINAL_V1.txt'
    marker.write_text('ABUTRON_ISOLATED_READONLY_TERMINAL_V1\r\n'+login+'\r\n'+nonce+'\r\n')
    marker.chmod(0o600)
    auth=runtime/'read-only-auth.ini'
    auth.write_text('[Common]\r\nLogin='+login+'\r\nPassword='<REDACTED>'password'])+
       '\r\nServer=Deriv-Demo\r\nKeepPrivate=0\r\nProxyEnable=0\r\n'+
       '[Experts]\r\nEnabled=1\r\nAllowLiveTrading=0\r\nAllowDllImport=0\r\n'+
       '[StartUp]\r\nExpert=ABUTRON\\AbutronDerivReadOnlySidecarV1\r\n'+
       'Symbol=Volatility 50 Index.0\r\nPeriod=M1\r\nShutdownTerminal=0\r\n')
    auth.chmod(0o600)
    doc['password']=None
    status=dict(status='STARTING',environment='DEMO',broker='Deriv',
                account_suffix='6207',native_binary_sha256=EXPECTED_SHA256,
                orders_submitted=0,execution_authority=False)
    atomic_json(health,status)
    env={**os.environ,'HOME':str(state),'WINEPREFIX':str(prefix),
         'WINEARCH':'win64','WINEDEBUG':'-all',
         'WINEDLLOVERRIDES':'mscoree,mshtml='}
    winconfig='Z:'+str(auth).replace('/','\\')
    process=subprocess.Popen([WINE,str(terminal/'terminal64.exe'),'/portable',
         '/config:'+winconfig],env=env,cwd=str(state),stdin=subprocess.DEVNULL,
         stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    started=time.monotonic()
    had_connection=False
    last_seen=time.monotonic()
    try:
        while time.monotonic()-started<180:
            a=verify_session(state,nonce,login)
            if a is not None:
                had_connection=True
                last_seen=time.monotonic()
                auth.unlink(missing_ok=True)
                atomic_json(health,{**status,**a,'status':'CONNECTED',
                       'broker_session_identity_verified':True,
                       'native_history_source_authenticated':True,'nonce':nonce})
                break
            if process.poll() is not None and not active_terminal_in_cgroup(state):
                if time.monotonic()-started>30:
                    break
            time.sleep(3)
        if not had_connection:
            atomic_json(health,{**status,'status':'BROKER_AUTH_NOT_VERIFIED'})
            raise RuntimeError('MT5_READONLY_BROKER_AUTH_OR_EXPERT_STARTUP_FAILED')
        while True:
            a=verify_session(state,nonce,login)
            if a is None:
                if time.monotonic()-last_seen>35:
                    atomic_json(health,{**status,'status':'BROKER_PROOF_STALE',
                       'nonce':nonce,'broker_session_identity_verified':False})
                    raise RuntimeError('BROKER_SIDECAR_HEARTBEAT_STALE')
            else:
                last_seen=time.monotonic()
                atomic_json(health,{**status,**a,'status':'CONNECTED','nonce':nonce,
                   'broker_session_identity_verified':True,
                   'native_history_source_authenticated':True})
            if process.poll() is not None and not active_terminal_in_cgroup(state):
                raise RuntimeError('BROKER_READONLY_TERMINAL_EXITED')
            time.sleep(10)
    finally:
        auth.unlink(missing_ok=True)
        if process.poll() is None:
            process.terminate()
            try:process.wait(timeout=8)
            except subprocess.TimeoutExpired:process.kill()

if __name__=='__main__':
    try:sys.exit(run() or 0)
    except Exception as e:
        print('READONLY_SIDECAR_FAIL_CLOSED',type(e).__name__,str(e),file=sys.stderr)
        sys.exit(1)
