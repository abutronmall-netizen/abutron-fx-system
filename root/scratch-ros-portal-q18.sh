cd /var/lib/apex-signup/client-trade-history
python3 - <<'PY'
import json, os
for f in sorted(os.listdir('.')):
    if not (f.endswith('cb23b72.json') or f.endswith('4886d6.json')): continue
    d=json.load(open(f))
    print(f[-12:], sorted(d.keys()))
    print(json.dumps({k:v for k,v in d.items() if k not in ('deals','closed','history','trades','closed_trades')})[:1800])
PY
echo "== runner positions source"
sed -n 1000,1032p /opt/abutron-ic-demo-trading/ic_demo_runner.py
grep -n "positions" /opt/abutron-ic-demo-trading/ic_demo_runner.py | head -30
