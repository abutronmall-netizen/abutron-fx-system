sed -n 140,175p /opt/abutron-ic-demo-trading/ic_demo_runner.py
echo "== feed unit"
systemctl cat apex-ros-activity-feed.service | grep -vE "^#"
ls -ld /var/lib/apex-signup /var/lib/apex-signup/client-trade-history
ls -la /var/lib/apex/operator-live/ros-activity.json
