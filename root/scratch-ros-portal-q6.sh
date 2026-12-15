date -u
echo "== failed"; systemctl --failed --no-legend
echo "== ros scan journal"; journalctl -u abutron-research-os.service --since "-3h" --no-pager -o short-iso | tail -25
echo "== timer"; systemctl list-timers --all --no-legend 'abutron-research-os.timer' 'apex-ros-activity-feed.timer'
echo "== files"; ls -la --time-style=full-iso /var/lib/apex/operator-live/research-os.json /var/lib/apex/operator-live/ros-activity.json /var/www/apex-landing/research-os/
echo "== activity journal"; journalctl -u apex-ros-activity-feed.service --since "-1h" --no-pager -o short-iso | grep -iE "error|fail|traceback" | tail -10
echo "== ic runners"; systemctl list-units --all --no-legend '*ic*' '*ros*' | cut -c1-170
echo "== favicon"; grep -n "favicon\|icon" /opt/apex/runtime/apex_ui/static/ros-ui/index.html; ls /opt/apex/runtime/apex_ui/static/ | grep -i fav
