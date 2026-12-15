echo "== titles"
grep -rl "Research OS</title>" /var/www /opt /srv 2>/dev/null | head -30
echo "== nginx"
grep -rn "research-os\|research_os" /etc/nginx/ 2>/dev/null | cut -c1-240 | head -40
echo "== landing"
ls -la /var/www/apex-landing/ /var/www/apex-landing/*/ 2>&1 | head -80
echo "== caddy?"
systemctl list-units --no-legend 'caddy*' 'nginx*' | cut -c1-120
