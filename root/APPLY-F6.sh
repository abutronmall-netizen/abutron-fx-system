#!/bin/bash
# DRAFT - NOT RUN. F6: MT5 session manager torn-heartbeat-read debounce. Needs restart of
# abutron-client-mt5-manager.service (terminals are separate systemd units and are NOT restarted).
# Shared with live-account monitoring (status only; live trading stays off). Do in a quiet window
# with David's explicit approval; preferably when 0512/1622 are flat.
set -euo pipefail
TS=$(date -u +%Y%m%dT%H%M%SZ); B=/root/backups/mt5-manager-hb-debounce-$TS; mkdir -p $B
F=/opt/abutron-v9-native-runtime/mt5_session_manager.py
cp -a $F $B/mt5_session_manager.py; sha256sum $B/mt5_session_manager.py > $B/SHA256SUMS
python3 - "$F" <<'PY'
import sys;p=sys.argv[1];s=open(p).read()
old='''  return path.read_text(encoding="utf-8-sig").splitlines()==expected\n'''
new='''  # The EA rewrites this file every 3 s with truncate+write; a read can land on the
  # empty intermediate state. Re-read (mtime limit above unchanged) before failing closed.
  for _ in range(3):
   if path.read_text(encoding="utf-8-sig").splitlines()==expected:return True
   time.sleep(0.15)
  return False\n'''
assert s.count(old)==1; open(p,'w').write(s.replace(old,new))
PY
python3 -m py_compile $F
printf 'F6 %s: attest() heartbeat re-read x3 (0.15 s) before REVERIFYING. Original in this dir.\n' $TS > $B/MANIFEST
printf '#!/bin/bash\nset -e\ncd %s && sha256sum -c SHA256SUMS && cp -a %s/mt5_session_manager.py %s && systemctl restart abutron-client-mt5-manager.service\n' $B $B $F > $B/REVERT; chmod 700 $B/REVERT
systemctl restart abutron-client-mt5-manager.service
echo "backup+revert: $B"
