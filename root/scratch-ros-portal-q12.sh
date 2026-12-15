systemctl cat apex-ros-activity-feed.service | grep Exec
F=$(systemctl cat apex-ros-activity-feed.service | grep -oE "/[^ ]+\.py" | head -1)
echo "feed script: $F"
grep -n "open_count\|open_positions\|floating" "$F" | head -30
