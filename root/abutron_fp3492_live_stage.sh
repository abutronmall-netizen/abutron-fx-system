#!/usr/bin/env bash
# ABUTRON FX / FP Markets LIVE <num> — account-bound LIVE bridge source build
# Source build and integrity staging ONLY: no orders, no MT5 restart, no CRM changes.
# The complete LIVE dispatcher, risk/receipt reconciliation and broker test must
# be implemented and validated before a separate, explicitly authorized cutover.
set -Eeuo pipefail
umask 077
[[ ${EUID:-1} -eq 0 ]] || { echo 'RUN_AS_ROOT' >&2; exit 2; }
CID='38f731a629055234670f5a86f5409eba'
DEMO_CID='6c396441ac5d4b76b2f1ffaf2951beb3'
DB='/var/lib/apex-signup/accounts.sqlite3'
SRC='/home/dcagent/.abutron-fp-recovery-compiler-20261105/AbutronOptionCExistingFPV113.mq5'
INC='/home/dcagent/.abutron-fp-recovery-compiler-20261105/AdaptiveRiskProofV2.mqh'
COMPILER='/opt/abutron/client-mt5-template-v2/MetaEditor64.exe'
WINE_PREFIX='/home/dcagent/.wine-abutron-fp-compile-v11-20261105'
TS="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP="/var/backups/abutron-fp3492-live-stage-${TS}"
WORK="/home/dcagent/.abutron-fp3492-live-build-${TS}"
RELEASE="/usr/local/lib/abutron-fp3492-live-candidate-${TS}"
trap 'echo "STAGING_FAILED line=$LINENO; no LIVE trading permissions changed. BACKUP=${BACKUP}" >&2' ERR
for p in "$SRC" "$INC" "$DB" "$COMPILER"; do
  [[ -f "$p" && ! -L "$p" ]] || { echo "MISSING_OR_UNTRUSTED: $p" >&2; exit 3; }
done
[[ -d "$WINE_PREFIX" ]] || { echo 'NO_ISOLATED_WINE_COMPILER_PREFIX' >&2; exit 4; }
[[ $(sha256sum "$SRC" | awk '{print $1}') == '7dc67a4eea9f8e94eb90369b01a403ba55c6f0956653969e57629b4b3f3bf953' ]] || { echo 'V113_SOURCE_HASH_CHANGED' >&2; exit 5; }
[[ $(sha256sum "$INC" | awk '{print $1}') == 'e2e4e01ef5e96f888f687a45e21de83cfc78b419787a0c3667d96914d1cc3c44' ]] || { echo 'V113_RISK_INCLUDE_HASH_CHANGED' >&2; exit 6; }

python3 - "$CID" "$DEMO_CID" "$DB" <<'PY'
import sqlite3,json,time,sys
from pathlib import Path
live,demo,db=sys.argv[1:]
c=sqlite3.connect('file:'+db+'?mode=ro',uri=True)
r=c.execute('SELECT account_id,broker,environment,account_reference,broker_server,status,worker_binding FROM apex_mt5_connections WHERE id=?',(live,)).fetchone()
assert r and r[1:]==('FP Markets','LIVE','<num>','FPMarketsSC-Live','CONNECTED','abutron-client-mt5-'+live),('LIVE_ACCOUNT_IDENTITY_NOT_VERIFIED',r)
t=c.execute('SELECT desired_enabled,effective_enabled FROM apex_trade_controls WHERE connection_id=?',(live,)).fetchone()
assert t==(0,0),('LIVE_EXECUTION_STATE_CHANGED',t)
q=c.execute('SELECT requested_enabled FROM apex_live_trading_requests WHERE connection_id=?',(live,)).fetchone()
assert q==(1,),('LIVE_CUSTOMER_REQUEST_MISSING',q)
d=c.execute('SELECT environment,status FROM apex_mt5_connections WHERE id=?',(demo,)).fetchone()
assert d==('DEMO','CONNECTED'),('DEMO_CONTROL_ACCOUNT_CHANGED',d)
hp=Path('/var/lib/private')/('abutron-client-mt5-'+live)/'worker-health.json'
h=json.loads(hp.read_text())
assert h.get('id')==live and h.get('mode')=='LIVE' and h.get('status')=='CONNECTED' and h.get('heartbeat_fresh') is True and time.time()-hp.stat().st_mtime<20,'LIVE_SESSION_STALE'
hb=hp.parent/'terminal/MQL5/Files'/('ABUTRON_SESSION_HEARTBEAT_V1_'+h['nonce']+'.txt')
assert hb.is_file() and time.time()-hb.stat().st_mtime<20,'LIVE_NATIVE_HEARTBEAT_MISSING'
expected=['ABUTRON_MT5_NATIVE_HEARTBEAT_V1',h['nonce'],h['proof_owner'],'FP_MARKETS','FPMarketsSC-Live','LIVE','CONNECTED','NO_ORDER_FUNCTIONS']
assert hb.read_text(encoding='utf-8-sig').splitlines()==expected,'LIVE_NATIVE_SESSION_MISMATCH'
print('ACCOUNT_PREFLIGHT_PASS: broker LIVE <num>; customer requested; effective OFF; independent worker fresh')
PY

install -d -m 0700 "$BACKUP"
python3 - "$DB" "$BACKUP/accounts-before.sqlite3" <<'PY'
import sqlite3,sys
src=sqlite3.connect('file:'+sys.argv[1]+'?mode=ro',uri=True)
dst=sqlite3.connect(sys.argv[2]);src.backup(dst);src.close();dst.close()
PY
chmod 0600 "$BACKUP/accounts-before.sqlite3"
cp -p -- "$SRC" "$INC" "$BACKUP/"
# The LIVE terminal is not modified at all by this operation.
install -d -m 0700 "$WORK"
chown dcagent:dcagent "$WORK"
python3 - "$SRC" "$INC" "$WORK" <<'PY'
from pathlib import Path
import sys,re,hashlib
source,include,work=map(Path,sys.argv[1:])
s=source.read_text(encoding='utf-8-sig')
i=include.read_text(encoding='utf-8-sig')
# Source rewrite is limited to a separately named candidate. It does not
# install an order-capable binary into any LIVE terminal.
checks={'EnableNativeDemoOrders':1,'ACCOUNT_TRADE_MODE_DEMO':1,
        'FPMarketsSC-Demo':2,'SEND_DEMO_ONLY':1}
for token,minimum in checks.items():
 assert s.count(token)>=minimum,('V113_SOURCE_CONTRACT_CHANGED',token,s.count(token))
assert '#include "AdaptiveRiskProofV2.mqh"' in s
assert 'void HandleRequest()' in s and 'OrderSend(req,res)' in s
assert s.count('#define MAGIC <num>')==1
# Separate namespace, account, trade mode, protocol and order directory.
s=s.replace('ACCOUNT_TRADE_MODE_DEMO','ACCOUNT_TRADE_MODE_REAL')
s=s.replace('EnableNativeDemoOrders','EnableNativeLiveOrders')
s=s.replace('VerifiedDemoAccount','VerifiedLiveAccount')
s=s.replace('FPMarketsSC-Demo','FPMarketsSC-Live')
s=s.replace('ABUTRON_FP_', 'ABUTRON_FP_LIVE_')
s=s.replace('ABUTRON_FP\\\\','ABUTRON_FP_LIVE\\\\')
s=s.replace('APEX_FP_NATIVE_', 'APEX_FP_LIVE_NATIVE_')
s=s.replace('SEND_DEMO_ONLY', 'SEND_LIVE_ONLY')
s=s.replace('#define MAGIC <num>','#define MAGIC <num>')
s=s.replace('FP_DEMO','FP_LIVE')
s=s.replace('DEMO','LIVE')
# Reject accidental mixed or doubled namespaces.  LIVE source stays OFF by default.
assert 'ACCOUNT_TRADE_MODE_DEMO' not in s and 'FPMarketsSC-Demo' not in s
assert 'SEND_DEMO_ONLY' not in s and 'ABUTRON_FP_LIVE_LIVE' not in s
assert 'input bool EnableNativeLiveOrders = false;' in s
assert 'ACCOUNT_TRADE_MODE_REAL' in s and 'SEND_LIVE_ONLY' in s
# Require exact account login in the broker-native identity predicate.
assert s.count('IntegerToString((long)AccountInfoInteger(ACCOUNT_LOGIN))==gLogin &&')==1
s=s.replace('IntegerToString((long)AccountInfoInteger(ACCOUNT_LOGIN))==gLogin &&',
  'IntegerToString((long)AccountInfoInteger(ACCOUNT_LOGIN))==gLogin &&\n   AccountInfoInteger(ACCOUNT_LOGIN)==<num> &&')
s=s.replace('#property version "1.10"','#property version "1.11"')
# Isolate the risk intent namespace as well; the original adaptive formulas
# remain untouched, including native OrderCalcProfit and 0.10%/20% constraints.
i=i.replace('ABUTRON_FP_', 'ABUTRON_FP_LIVE_')
i=i.replace('ABUTRON_FP\\\\','ABUTRON_FP_LIVE\\\\')
assert 'OrderCalcProfit' in s and 'OptionCWriteIntent' in s
assert '0.10' in s and '20' in s
assert 'ABUTRON_FP_LIVE_LIVE' not in i
out=work/'AbutronFPLiveOrderBridge3492.mq5'
out.write_text(s,encoding='utf-8')
inc=work/'AdaptiveRiskProofV2.mqh'
inc.write_text(i,encoding='utf-8')
print('LIVE_SOURCE_GENERATED',hashlib.sha256(out.read_bytes()).hexdigest())
print('LIVE_INCLUDE_GENERATED',hashlib.sha256(inc.read_bytes()).hexdigest())
print('SOURCE_ORDER_INPUT_DEFAULT_OFF=True')
PY
chown dcagent:dcagent "$WORK"/*.mq5 "$WORK"/*.mqh
chmod 0600 "$WORK"/*.mq5 "$WORK"/*.mqh
SRCWIN="Z:$(printf '%s' "$WORK/AbutronFPLiveOrderBridge3492.mq5" | sed 's#/#\\#g')"
LOGWIN="Z:$(printf '%s' "$WORK/AbutronFPLiveOrderBridge3492.log" | sed 's#/#\\#g')"
echo 'COMPILING_SEPARATE_LIVE_CANDIDATE_IN_ISOLATED_WINE...'
set +e
runuser -u dcagent -- env WINEPREFIX="$WINE_PREFIX" WINEDEBUG=-all timeout 100s xvfb-run -a wine "$COMPILER" "/compile:${SRCWIN}" "/log:${LOGWIN}" >"$BACKUP/compiler-console.txt" 2>&1
rc=$?
set -e
python3 - "$WORK" "$rc" <<'PY'
from pathlib import Path
import sys
work=Path(sys.argv[1]);code=int(sys.argv[2]);log=work/'AbutronFPLiveOrderBridge3492.log';out=work/'AbutronFPLiveOrderBridge3492.ex5'
body=log.read_bytes().decode('utf-16','replace') if log.is_file() else ''
last=[x.strip() for x in body.splitlines() if 'Result:' in x]
print('METAEDITOR_EXIT',code,'RESULT',last[-1] if last else 'MISSING')
if not (code==0 and last and '0 errors' in last[-1] and out.is_file() and out.stat().st_size>5000):
 raise SystemExit('LIVE_SOURCE_COMPILATION_NOT_VERIFIED; no candidate installed')
PY
install -d -m 0700 "$RELEASE"
install -m 0600 "$WORK/AbutronFPLiveOrderBridge3492.mq5" "$RELEASE/"
install -m 0600 "$WORK/AdaptiveRiskProofV2.mqh" "$RELEASE/"
install -m 0600 "$WORK/AbutronFPLiveOrderBridge3492.ex5" "$RELEASE/"
install -m 0600 "$WORK/AbutronFPLiveOrderBridge3492.log" "$RELEASE/"
sha256sum "$RELEASE"/* > "$RELEASE/SHA256SUMS"
chmod 0600 "$RELEASE/SHA256SUMS"
cat > "$RELEASE/STATUS.txt" <<'STATUS'
SOURCE_COMPILED_NOT_DEPLOYED
NOT_A_LIVE_EXECUTION_RELEASE
Missing before any LIVE order authority:
 - Account-bound LIVE native history / broker OrderCalcProfit risk evidence
 - LIVE native quote/trade-mode and APEX 1.1 decision journal
 - Unique LIVE Python single-writer with durable no-replay ledger
 - LIVE CRM activation ACK and request-scope authorization
 - LIVE order-receipt to broker-history reconciliation
 - Native terminal attachment, supervised execution and rollback validation
No trading services, CRM switches or MT5 terminal files changed by this script.
STATUS
chmod 0600 "$RELEASE/STATUS.txt"
cp -p -- "$RELEASE/STATUS.txt" "$BACKUP/STATUS.txt"
echo "STAGED_LIVE_SOURCE_BUILD=$RELEASE"
echo "BACKUP=$BACKUP"
echo 'NO_LIVE_TRADING_ENABLED; no terminal or CRM files modified'
echo 'LIVE_BRIDGE_COMPILED_CANDIDATE_ONLY — separate runtime integration still required'
