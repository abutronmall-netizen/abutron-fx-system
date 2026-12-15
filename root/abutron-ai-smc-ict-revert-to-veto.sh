#!/usr/bin/env bash
# Emergency fallback to the previously verified Deriv DEMO veto-only filter.
# Does not touch live accounts, MT5 EAs, broker orders, positions, or services.
set -Eeuo pipefail
[[ "$(id -u)" -eq 0 ]] || { echo 'RUN_AS_ROOT'; exit 1; }
/usr/bin/python3 -B - <<'PY'
import json,os,tempfile
from pathlib import Path
p=Path('/etc/apex/ai-smc-ict-demo-veto.json')
if not p.is_file() or p.is_symlink():raise RuntimeError('NO_TRUSTED_DEMO_POLICY')
j=json.loads(p.read_text())
if (j.get('schema')!='abutron.apex.ai_smc_ict.demo_veto_policy.v1'
    or j.get('environment')!='DERIV_DEMO'
    or j.get('mode') not in ('mandatory_confirm','veto_only')
    or j.get('live_allowed') is not False):
    raise RuntimeError('INVALID_POLICY_CANNOT_ROLLBACK_AUTOMATICALLY')
j['mode']='veto_only'
j['enabled']=True
fd,tmp=tempfile.mkstemp(prefix='.rollback-demoveto-',dir=p.parent)
try:
 with os.fdopen(fd,'w') as f:
  json.dump(j,f,indent=2,sort_keys=True);f.flush();os.fsync(f.fileno())
 os.chmod(tmp,0o600);os.chown(tmp,0,0);os.replace(tmp,p)
finally:
 if os.path.exists(tmp):os.unlink(tmp)
print('DEMO_AI_SMC_ICT_RETURNED_TO_VETO_ONLY')
PY
