cd /opt/apex/runtime/apex_ui/static/ros-ui/ui
echo "== fetch targets"
grep -oE "fetch\([^)]{0,120}\)" index-ic1.js | sort -u | head -30
grep -oE "[`\"'][^\"'` ]*(api|/research-os/|\.json)[^\"'` ]*[`\"']" index-ic1.js | sort -u | head -40
echo "== hashes"
for p in /apex/ /apex/login /apex/ui/index-ic1.js /apex/ui/index-BzUZ2mPK.css /apex/api/ros /research-os/market-trend.json /research-os/research-os-panel.js /research-os/research-os-panel.css; do printf "%s " "$p"; curl -s -o /dev/null -w "%{http_code} %{size_download} %{content_type}\n" "https://abutronfx.online$p"; done
echo "== operator-live"
ls -la --time-style=full-iso /var/lib/apex/operator-live/ | head -40
echo "== ros timers"
systemctl list-timers --all --no-legend | grep -i "research\|ros\|feed\|trend\|backfill" | cut -c1-200
