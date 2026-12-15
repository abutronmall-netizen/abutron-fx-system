#!/usr/bin/env bash
# ABUTRON 9244 only: private SSH-forwarded graphical access to EXISTING MT5.
# No terminal restart, no orders, no EA modification, no terminal updates.
set -Eeuo pipefail
umask 077
[[ "$(id -u)" -eq 0 ]] || { echo "RUN_AS_ROOT"; exit 1; }
base=/run/abutron-mt5-9244-history-access
port=15902
unit=abutron-client-mt5-1ead1f08b44dc5ae284eadc9554b1381.service
install -d -m 0700 "$base"
if ss -H -lnt "( sport = :$port )" | grep -q LISTEN; then
  echo "9244 VNC ALREADY LISTENING on 127.0.0.1:$port"
  if [[ -s "$base/vnc-display-password" ]]; then
    printf 'PRIVATE VNC PASSWORD: '; cat "$base/vnc-display-password"; echo
  fi
  exit 0
fi
[[ "$(systemctl is-active "$unit")" == active ]] || { echo "ABORT: 9244 MT5 worker offline"; exit 1; }
main="$(systemctl show "$unit" -p MainPID --value)"
wrapper="$(pgrep -P "$main" -x xvfb-run | head -n1 || true)"
[[ -n "$wrapper" ]] || { echo "ABORT: live MT5 Xvfb wrapper missing"; exit 1; }
xpid="$(pgrep -P "$wrapper" -x Xvfb | head -n1 || true)"
[[ -n "$xpid" ]] || { echo "ABORT: MT5 Xvfb process missing"; exit 1; }
mapfile -d '' -t arguments < "/proc/$xpid/cmdline"
display=""
auth=""
for ((i=0;i<${#arguments[@]};i++)); do
  [[ "${arguments[i]}" =~ ^:[0-9]+$ ]] && display="${arguments[i]}"
  if [[ "${arguments[i]}" == "-auth" ]] && (( i+1<${#arguments[@]} )); then auth="${arguments[i+1]}"; fi
done
[[ -n "$display" && -n "$auth" ]] || { echo "ABORT: authenticated MT5 display not detected"; exit 1; }
password="$(openssl rand -base64 6 | tr '+/' 'XY' | cut -c1-8)"
printf '%s' "$password" > "$base/vnc-display-password"
chmod 0600 "$base/vnc-display-password"
x11vnc -storepasswd "$password" "$base/vnc.pass" >/dev/null 2>&1
chmod 0600 "$base/vnc.pass"
nsenter -t "$xpid" -m -- install -d -m 0700 /tmp/abutron-mt5-history-view
nsenter -t "$xpid" -m -- env DISPLAY="$display" XAUTHORITY="$auth" \
 x11vnc -display "$display" -auth "$auth" -localhost -rfbport "$port" \
 -rfbauth "$base/vnc.pass" -forever -shared -noxdamage -noshm \
 -bg -o /tmp/abutron-mt5-history-view/9244.log >/dev/null
ss -H -lnt "( sport = :$port )" | grep -q '127.0.0.1:15902' || { echo "ABORT: localhost port not listening"; exit 1; }
echo "READY: Deriv DEMO 9244 MT5 display, local VNC 127.0.0.1:15902"
echo "Bitvise C2S: local 127.0.0.1 port 15902 to remote 127.0.0.1 port 15902"
echo "PRIVATE VNC PASSWORD: $password"
echo "Do not approve LiveUpdate, change Algo Trading, or restart MT5."
