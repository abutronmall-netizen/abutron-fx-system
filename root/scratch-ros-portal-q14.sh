systemctl cat abutron-client-trade-history-ro.service 2>/dev/null | grep -E "Exec|ReadOnlyPaths|ReadWritePaths" | cut -c1-300
ls -la --time-style=+%m-%d_%H:%M /var/lib/abutron-client-trade-history* /var/www/apex-landing/account/api 2>/dev/null | head
