ls -la /opt/apex/runtime/apex_ui/static/ros-* /opt/apex/runtime/apex_ui/static/ros-ui/
echo "== routes"
grep -n "@app\.\(get\|route\|post\)\|add_url_rule\|path ==\|startswith(" /opt/apex/runtime/apex_ui/app.py | cut -c1-200 | head -80
echo "== ros route context"
sed -n 355,420p /opt/apex/runtime/apex_ui/app.py
