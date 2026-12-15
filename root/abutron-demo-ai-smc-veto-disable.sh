#!/usr/bin/env bash
# Emergency APEX AI/SMC veto disable; returns to existing APEX scanner behavior.
set -Eeuo pipefail
[[ "$(id -u)" -eq 0 ]] || exit 1
/usr/bin/python3 -B - <<'PY'
from pathlib import Path
import json,os,tempfile
path=Path('/etc/apex/ai-smc-ict-demo-veto.json')
assert path.is_file() and not path.is_symlink()
doc=json.loads(path.read_text())
assert doc['schema']=='abutron.apex.ai_smc_ict.demo_veto_policy.v1'
assert doc['environment']=='DERIV_DEMO' and doc['mode'] in ('veto_only','mandatory_confirm')
doc['enabled']=False
fd,tmp=tempfile.mkstemp(prefix='.veto-disable-',dir=path.parent)
try:
 with os.fdopen(fd,'w') as out:
  json.dump(doc,out,sort_keys=True,indent=2);out.flush();os.fsync(out.fileno())
 os.chmod(tmp,0o600);os.chown(tmp,0,0);os.replace(tmp,path)
finally:
 if os.path.exists(tmp):os.unlink(tmp)
print('DEMO_AI_SMC_ICT_VETO_DISABLED_EXISTING_APEX_SCANNER_UNCHANGED')
PY
