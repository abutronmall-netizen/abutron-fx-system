cat /opt/apex/runtime/apex_ui/static/ros-ui/index.html; echo; ls -la /opt/apex/runtime/apex_ui/static/ros-ui/ui/
echo "== apex prefix / ros json"
grep -n "ROS_JSON\|def apex_prefix" -A3 /opt/apex/runtime/apex_ui/app.py | head -20
echo "== caddy apex"
grep -n "apex\|handle\|reverse_proxy\|root" /etc/caddy/Caddyfile | cut -c1-180 | head -60
echo "== client portal research-os"
ls -la /var/www/apex-landing/account/client/ /var/www/apex-landing/account/admin/
grep -rln "research-os" /var/www/apex-landing/account/ 2>/dev/null
