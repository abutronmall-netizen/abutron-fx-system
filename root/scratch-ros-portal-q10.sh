for a in 9310 9839; do echo "== $a"; python3 - <<PY
import json
d=json.load(open('/var/lib/abutron-ic-demo-$a/status.json'))
def flat(o,p=''):
    if isinstance(o,dict):
        for k,v in o.items(): flat(v,p+'.'+k)
    elif isinstance(o,list):
        print(p,'list',len(o), json.dumps(o)[:300])
    else:
        print(p,'=',str(o)[:120])
flat(d)
PY
done
