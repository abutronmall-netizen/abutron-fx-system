journalctl -u abutron-ic-demo-9839.service --since "-40min" --no-pager -o short-iso | tail -6 | cut -c1-600
echo ====
journalctl -u abutron-ic-demo-9310.service --since "-40min" --no-pager -o short-iso | tail -4 | cut -c1-600
echo ==== status files
ls -la --time-style=+%H:%M:%S /var/lib/abutron-ic-demo*/ 2>/dev/null | head -30
