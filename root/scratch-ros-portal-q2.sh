ls -la /opt/apex/runtime/apex_ui/static/ /opt/apex/runtime/apex_ui/static/ros-ui/ | head -60
echo "== titles"
grep -o "<title>[^<]*</title>" /opt/apex/runtime/apex_ui/static/ros-index.html /opt/apex/runtime/apex_ui/static/ros-ui/index.html
echo "== caddy"
grep -rn "ros\|research" /etc/caddy/Caddyfile 2>/dev/null | cut -c1-200 | head -40
echo "== route refs in apex app"
grep -rn "ros-index\|ros-ui\|\"/ros\"" /opt/apex/runtime/apex_ui/*.py 2>/dev/null | cut -c1-200 | head -30
