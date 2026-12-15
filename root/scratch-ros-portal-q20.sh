date -u
for a in 9310 9839; do echo "$a suffix: $(python3 -c "import json;print(json.load(open('/var/lib/abutron-ic-demo-$a/status.json')).get('connection_id_suffix'))")"; systemctl cat abutron-ic-demo-$a.service | grep -E "IGNORE_MAGICS|^Environment" | sed -E 's/(PASS|PASSWORD|SECRET|TOKEN)[^ ]*/\1=<hidden>/g'; grep -ls "IGNORE_MAGICS" /etc/abutron/*$a* 2>/dev/null; done
grep -h "IGNORE_MAGICS" /etc/abutron/*.env 2>/dev/null | sort | uniq -c
ls -la --time-style=+%H:%M:%S /usr/local/sbin/apex-ros-activity-feed.py
