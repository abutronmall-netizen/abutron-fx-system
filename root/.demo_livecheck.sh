# usage: livecheck.sh OUTPREFIX
D=/etc/systemd/system
{ ls -d $D/*5274* $D/*9392* $D/*0322* $D/*6310* $D/*5176* $D/abutron-fpmarkets-native-feed.* $D/abutron-customer-wide-risk-readonly.service* 2>/dev/null; } | while read p; do find $p -type f -o -type l; done | sort -u | xargs sha256sum > $1.units.sha256
find /opt/abutron-v9-live-* /opt/apex-client-mt5 /opt/apex-client-mt5-fpack-v117-*[0-9] /usr/local/sbin $(cat /root/backups/btc-risk35-20261205T161811Z/pubpath.txt) -type f -not -path "*__pycache__*" 2>/dev/null | sort | xargs sha256sum > $1.trees.sha256
python3 - "$1" <<'EOP'
import json, sys, hashlib
d = json.load(open("/var/lib/abutron-v4-broker-crm-supervisor-6207/customer-wide-risk-evidence.json"))
out = {}
for o, g in d.get("owners", {}).items():
    for c in g.get("connections", []):
        if c.get("environment") == "LIVE":
            out[c.get("account_masked")] = hashlib.sha256(json.dumps(c, sort_keys=True).encode()).hexdigest()
json.dump({"checked_utc": d.get("checked_utc"), "live": out}, open(sys.argv[1] + ".evidence-live.json", "w"), indent=1)
print("live evidence records:", len(out), "checked_utc", d.get("checked_utc"))
EOP
