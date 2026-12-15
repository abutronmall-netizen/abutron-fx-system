date -u
ls -la --time-style=full-iso /var/www/apex-landing/research-os/
python3 -c "import json;d=json.load(open('/var/www/apex-landing/research-os/market-trend.json'));print('generated_at',d.get('generated_at'),'panel_live',d.get('panel_live'),'track',d['track_record'].get('generated_at'))"
systemctl cat abutron-ros-panel-live.service abutron-ros-panel-live.timer 2>&1 | grep -vE "^#"
systemctl status abutron-ros-panel-live.service abutron-ros-panel-live.timer --no-pager 2>&1 | head -30
journalctl -u abutron-ros-panel-live.service --since "-15min" --no-pager -o short-iso | tail -20
