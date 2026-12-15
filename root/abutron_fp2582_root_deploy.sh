#!/usr/bin/env bash
# ABUTRON FX — FP Markets DEMO <num> native single-writer deployment
# 2026-11-13. This is DEMO ONLY; no LIVE bridge is installed or enabled.
# Uses the previously deployed and inspected FP 1636 router source as a template.
set -Eeuo pipefail
umask 077
trap 'echo "DEPLOY FAILED at line $LINENO; rollback copies: ${BAK:-not yet created}" >&2' ERR

CID='6c396441ac5d4b76b2f1ffaf2951beb3'
LIVE_CID='38f731a629055234670f5a86f5409eba'
SRC='/opt/apex-client-mt5/fpmarkets-execution/fp_signal_order_router_apex11_1636.py'
DST='/opt/apex-client-mt5/fpmarkets-execution/fp_signal_order_router_apex11_2582.py'
ACK='/opt/apex-client-mt5/fpmarkets-execution/fp_demo_activation_ack_2582.py'
CFG='/etc/abutron/fp-demov1-execution-2582.json'
RISK='/etc/abutron/optionc-fp2582-010.json'
DB='/var/lib/apex-signup/accounts.sqlite3'
STATE='/var/lib/abutron-fp-execution/2582'
NATIVE="/var/lib/private/abutron-client-mt5-${CID}/terminal/MQL5/Files/ABUTRON_FP"
UNIT='/etc/systemd/system/fp-demo-single-writer-preflight-2582.service'
TIMER='/etc/systemd/system/fp-demo-single-writer-preflight-2582.timer'
DROP='/etc/systemd/system/fp-demo-single-writer-preflight-2582.service.d/native-fp-demo-2582-writedir.conf'
BAK="/var/backups/abutron-fp2582-root-deploy-$(date -u +%Y%m%dT%H%M%SZ)"

[[ $EUID == 0 ]] || { echo 'RUN AS ROOT' >&2; exit 2; }
for p in "$SRC" "$ACK" "$CFG" "$RISK" "$DB"; do [[ -f $p && ! -L $p ]] || { echo "MISSING_OR_SYMLINK: $p" >&2; exit 3; }; done
[[ ! -e $UNIT && ! -e $TIMER && ! -e $DROP ]] || { echo '2582 SYSTEMD UNITS ALREADY EXIST: inspect before overwriting' >&2; exit 4; }
[[ $(sha256sum "$SRC" | awk '{print $1}') == 'c93203e37de33713256771a508e30601d68617d696aaacbc354451dce895425f' ]] || { echo '1636 SOURCE CHANGED: no blind deployment' >&2; exit 5; }
[[ $(sha256sum "$ACK" | awk '{print $1}') == '02cadf<num>ca77e6df12129a0e0166d4294a08e63e5cf4ad3d959bb5753d' ]] || { echo '2582 ACK SOURCE CHANGED: no blind approval' >&2; exit 6; }

# Preflight verifies account identity, the current broker-native proof, and
# that these changes cannot authorize LIVE or silently alter other DEMO accounts.
python3 - "$CID" "$LIVE_CID" "$DB" "$RISK" "$CFG" "$NATIVE" <<'PY'
import json,sqlite3,sys,time
from pathlib import Path
cid,live,db,risk,config,native=sys.argv[1:]
c=sqlite3.connect('file:'+db+'?mode=ro',uri=True)
r=c.execute('SELECT broker,environment,account_reference,broker_server,status FROM apex_mt5_connections WHERE id=?',(cid,)).fetchone()
t=c.execute('SELECT desired_enabled,effective_enabled FROM apex_trade_controls WHERE connection_id=?',(cid,)).fetchone()
assert r==('FP Markets','DEMO','<num>','FPMarketsSC-Demo','CONNECTED'),('ACCOUNT_IDENTITY_CHANGED',r)
assert t==(1,0),('CLIENT_SWITCH_CHANGED',t)
lr=c.execute('SELECT environment,status FROM apex_mt5_connections WHERE id=?',(live,)).fetchone()
lt=c.execute('SELECT desired_enabled,effective_enabled FROM apex_trade_controls WHERE connection_id=?',(live,)).fetchone()
assert lr==('LIVE','CONNECTED') and lt==(0,0),('LIVE_STATE_CHANGED',lr,lt)
rc=json.loads(Path(risk).read_text());cfg=json.loads(Path(config).read_text())
assert (rc.get('demo_only'),rc.get('fpmarkets_connection_allowlist'),rc.get('risk_budget_pct_per_trade'),rc.get('portfolio_ceiling_pct'))==(True,[cid],0.1,20), 'RISK_CONFIG_MISMATCH'
assert cfg=={'schema':'abutron.fpmarkets.demo.single_writer.config.v1','account':'FP Markets DEMO','enable_request_creation':False},'WRITER_NOT_INITIALLY_DISARMED'
root=Path('/var/lib/private')/('abutron-client-mt5-'+cid)
hp=root/'worker-health.json';h=json.loads(hp.read_text())
assert h.get('id')==cid and h.get('mode')=='DEMO' and h.get('status')=='CONNECTED' and h.get('heartbeat_fresh') is True and time.time()-hp.stat().st_mtime<20,'BROKER_WORKER_NOT_FRESH'
hb=root/'terminal/MQL5/Files'/('ABUTRON_SESSION_HEARTBEAT_V1_'+h['nonce']+'.txt')
assert hb.is_file() and time.time()-hb.stat().st_mtime<20,'BROKER_NATIVE_HEARTBEAT_MISSING'
assert hb.read_text(encoding='utf-8-sig').splitlines()==['ABUTRON_MT5_NATIVE_HEARTBEAT_V1',h['nonce'],h['proof_owner'],'FP_MARKETS','FPMarketsSC-Demo','DEMO','CONNECTED','NO_ORDER_FUNCTIONS'],'BROKER_SESSION_PROOF_MISMATCH'
recon=Path('/var/lib/abutron-fp-execution/2582/reconciliation/latest.json')
d=json.loads(recon.read_text())
assert d['status']=='RECONCILED_READONLY' and d.get('blockers')==[] and d.get('native_broker_open_risk_verified') is True and d.get('portfolio_risk_for_new_entries_verified') is True and time.time()-recon.stat().st_mtime<100,'BROKER_RISK_RECONCILIATION_MISSING'
assert Path(native).is_dir() and not Path(native).is_symlink(),'NATIVE_WRITER_DIRECTORY_MISSING'
print('PREFLIGHT_PASS: exact DEMO account, native session, 0.1%/20% risk, broker reconciliation, LIVE remains OFF')
PY

install -d -m 0700 "$BAK"
cp -p -- "$ACK" "$BAK/ack.original.py"
cp -p -- "$CFG" "$BAK/config.original.json"
if [[ -f $DST ]]; then
  echo '2582 ROUTER ALREADY EXISTS: inspect existing source before retrying' >&2
  exit 7
fi
python3 - "$DB" "$BAK/accounts-before.sqlite3" <<'PY'
import sqlite3,sys
source=sqlite3.connect('file:'+sys.argv[1]+'?mode=ro',uri=True)
dest=sqlite3.connect(sys.argv[2]);source.backup(dest);dest.close();source.close()
PY
chmod 0600 "$BAK/accounts-before.sqlite3"

# Create account-isolated router from the exact verified 1636 production source.
# Keep all of its native risk checks and non-replay ledger logic.
python3 - "$SRC" "$DST" "$ACK" "$BAK" <<'PY'
from pathlib import Path
import hashlib,py_compile,sys
src,dst,ack,backup=map(Path,sys.argv[1:])
s=src.read_text()
assert s.count('80cf848587fcec6311dd93560c1c46c6')==2
assert s.count('1636')==5
assert s.count('[FP0512_CID,CID]')==1
assert s.count('/etc/abutron/optionc-live-010.json')==1
s=s.replace('80cf848587fcec6311dd93560c1c46c6','6c396441ac5d4b76b2f1ffaf2951beb3')
s=s.replace('1636','2582')
s=s.replace('[FP0512_CID,CID]','[CID]')
s=s.replace('/etc/abutron/optionc-live-010.json','/etc/abutron/optionc-fp2582-010.json')
assert '80cf848587fcec6311dd93560c1c46c6' not in s and '/1636/' not in s
assert 'FP0512_CID,CID' not in s and '/etc/abutron/optionc-live-010.json' not in s
assert 'SEND_DEMO_ONLY' in s and 'NATIVE_REQUEST_PUBLISHED_WAIT_FOR_BROKER' in s
assert 'CID="6c396441ac5d4b76b2f1ffaf2951beb3"' in s
assert not dst.exists()
dst.write_text(s);dst.chmod(0o644)
py_compile.compile(str(dst),doraise=True)
sha=hashlib.sha256(dst.read_bytes()).hexdigest()
a=ack.read_text()
old='APPROVED_ROUTER_SHAS=frozenset()'
assert a.count(old)==1
# Pin this exact locally derived account-bound release; no wildcard allowlist.
a=a.replace(old,"APPROVED_ROUTER_SHAS=frozenset({'"+sha+"'})")
ack.write_text(a)
py_compile.compile(str(ack),doraise=True)
(backup/'router.sha256').write_text(sha+'\n')
print('ACCOUNT_BOUND_ROUTER_SHA256',sha)
print('ACK_EXACT_SOURCE_PIN_INSTALLED')
PY

install -d -m 0700 "$STATE/order-router"
install -d -m 0755 "$(dirname "$DROP")"
cat > "$UNIT" <<EOF
[Unit]
Description=ABUTRON FP DEMO 2582 APEX 1.1 single-writer dispatcher (account-scoped)
After=local-fs.target fp-native-reconcile-readonly-2582.service abutron-apex11-fp-2582-account-publisher-ro.service
Wants=fp-native-reconcile-readonly-2582.service abutron-apex11-fp-2582-account-publisher-ro.service
ConditionPathExists=$DST
[Service]
Type=oneshot
User=root
Group=root
WorkingDirectory=/opt/apex-client-mt5/fpmarkets-execution
ExecStart=/usr/bin/python3 -B $DST
UMask=0077
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateDevices=yes
PrivateTmp=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictAddressFamilies=AF_UNIX
IPAddressDeny=any
ReadWritePaths=$STATE $NATIVE
CPUQuota=50%
MemoryMax=250M
TasksMax=18
TimeoutStartSec=30
EOF
cat > "$DROP" <<EOF
[Service]
ReadWritePaths=$NATIVE
EOF
cat > "$TIMER" <<'EOF'
[Unit]
Description=ABUTRON FP DEMO 2582 account-bound single writer
[Timer]
OnBootSec=75s
OnUnitActiveSec=45s
AccuracySec=5s
Persistent=false
Unit=fp-demo-single-writer-preflight-2582.service
[Install]
WantedBy=timers.target
EOF
chmod 0644 "$UNIT" "$TIMER" "$DROP"

# Test the writer while its independent root-only config still has request creation OFF.
systemctl daemon-reload
systemctl start fp-demo-single-writer-preflight-2582.service
[[ $(systemctl show -P Result fp-demo-single-writer-preflight-2582.service) == success ]] || {
  echo 'DISARMED_WRITER_SERVICE_FAILED; review journal and rollback files' >&2; exit 8;
}

# The user has requested DEMO automatic execution and the CRM desired switch is ON.
# Actual order creation still requires native bridge readiness, APEX decisions,
# broker risk checks, isolated durable ledger and ACK effective ON.
python3 - "$CFG" <<'PY'
import json,os,sys,tempfile
from pathlib import Path
p=Path(sys.argv[1]);a=json.loads(p.read_text())
assert a['enable_request_creation'] is False
a['enable_request_creation']=True
fd,tmp=tempfile.mkstemp(dir=p.parent,prefix='.fp2582-arm-')
try:
 with os.fdopen(fd,'w') as f:
  json.dump(a,f,sort_keys=True,separators=(',',':'));f.write('\n');f.flush();os.fsync(f.fileno())
 os.chmod(tmp,0o600);os.replace(tmp,p)
finally:
 if os.path.exists(tmp):os.unlink(tmp)
PY
systemctl start fp-demo-native-activation-ack-2582.service
systemctl enable --now fp-demo-single-writer-preflight-2582.timer
# Run one exact preflight; this may publish a DEMO request only after broker
# readiness and the CRM effective switch have independently passed.
systemctl start fp-demo-single-writer-preflight-2582.service

python3 - "$CID" "$DB" "$BAK" <<'PY'
import json,sqlite3,subprocess,sys,time
from pathlib import Path
cid,db,backup=sys.argv[1:]
c=sqlite3.connect('file:'+db+'?mode=ro',uri=True)
t=c.execute('SELECT desired_enabled,effective_enabled,last_error FROM apex_trade_controls WHERE connection_id=?',(cid,)).fetchone()
p=Path('/var/lib/abutron-fp-execution/2582/activation/latest.json');a=json.loads(p.read_text()) if p.exists() else {}
q=Path('/var/lib/abutron-fp-execution/2582/reconciliation/latest.json');r=json.loads(q.read_text()) if q.exists() else {}
print('2582_CRM',t)
print('ACTIVATION',a.get('status'),a.get('reason'))
print('BROKER_RECONCILIATION',r.get('status'),r.get('blockers'))
print('VERIFIED_BROKER_ACK_COUNT',r.get('broker_verified_ack_count'))
print('UNKNOWN_RECEIPTS',r.get('receipt_counts',{}).get('UNKNOWN'))
print('WRITER_TIMER',subprocess.run(['systemctl','is-active','fp-demo-single-writer-preflight-2582.timer'],capture_output=True,text=True).stdout.strip())
print('BACKUP',backup)
print('NO_LIVE_BRIDGE_TOUCHED')
if t[1]!=1:
 print('PENDING: inspect activation.latest.json and journal; do NOT manufacture ON or an order receipt')
else:
 print('ACTIVATION_EFFECTIVE_ON; broker fill still requires native receipt + reconciliation verification')
PY
