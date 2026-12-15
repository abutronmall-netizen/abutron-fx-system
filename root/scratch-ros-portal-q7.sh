date -u
systemctl list-units --all --type=service,timer --no-legend --plain | awk '{print $1, $3, $4}' | grep -E "ic|ros|jm|um|ultima|runner|trend|research" | grep -v credentials
echo "== user@0"; systemctl status <email> --no-pager 2>&1 | head -8
