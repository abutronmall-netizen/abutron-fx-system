#!/usr/bin/env bash
# ABUTRON / read-only access setup for existing two isolated MT5 GUI sessions.
# Starts local-only password-protected VNC viewers, does not launch MT5 or alter orders.
set -Eeuo pipefail
umask 077
[[ "$(id -u)" == 0 ]] || { echo "Run as root or with sudo"; exit 1; }
base="/run/abutron-mt5-history-view"
install -d -m 0700 "$base"

for port in 15900 15901; do
  if ss -H -lnt "( sport = :$port )" | grep -q LISTEN; then
    echo "STOP: port $port is in use; no existing sessions were changed."
    exit 2
  fi
done

pass="$(openssl rand -base64 6 | tr '+/' 'XY')"
x11vnc -storepasswd "$pass" "$base/vnc.pass" >/dev/null 2>&1
chmod 0600 "$base/vnc.pass"

for entry in \
  "6207 abutron-client-mt5-d6fc2524ec373b8d1bc278a8be3ec635.service 15900" \
  "7593 abutron-client-mt5-<num>eee306da891258ad98c654919.service 15901"; do
  read -r suffix unit port <<<"$entry"
  [[ "$(systemctl is-active "$unit")" == active ]] || {
    echo "SKIP $suffix: existing worker not active"; continue;
  }
  main="$(systemctl show "$unit" -p MainPID --value)"
  wrapper="$(pgrep -P "$main" -x xvfb-run | head -n 1 || true)"
  [[ -n "$wrapper" ]] || { echo "SKIP $suffix: Xvfb wrapper not found"; continue; }
  xvfb="$(pgrep -P "$wrapper" -x Xvfb | head -n 1 || true)"
  [[ -n "$xvfb" ]] || { echo "SKIP $suffix: Xvfb process not found"; continue; }
  mapfile -d '' -t args < "/proc/$xvfb/cmdline"
  display=""; auth=""
  for ((i=0;i<${#args[@]};i++)); do
    [[ "${args[i]}" =~ ^:[0-9]+$ ]] && display="${args[i]}"
    if [[ "${args[i]}" == "-auth" ]] && (( i + 1 < ${#args[@]} )); then
      auth="${args[i+1]}"
    fi
  done
  [[ -n "$display" && -n "$auth" && -S "/proc/$xvfb/root/tmp/.X11-unix/X${display#:}" ]] || {
    echo "SKIP $suffix: authenticated display cannot be verified"; continue;
  }
  # /run is read-only inside the worker's mount namespace. Keep VNC logs
  # in a root-only writable /tmp directory *inside that same namespace*.
  nsenter -t "$xvfb" -m -- install -d -m 0700 /tmp/abutron-mt5-history-view
  nsenter -t "$xvfb" -m -- env DISPLAY="$display" XAUTHORITY="$auth" \
    x11vnc -display "$display" -auth "$auth" -localhost \
      -rfbport "$port" -rfbauth "$base/vnc.pass" -forever -shared -noxdamage -noshm \
      -bg -o "/tmp/abutron-mt5-history-view/$suffix.log" >/dev/null
  if ! ss -H -lnt "( sport = :$port )" | grep -q LISTEN; then
    echo "ERROR: VNC did not bind to localhost:$port; inspect namespace VNC log." >&2
    exit 3
  fi
  echo "READY: Deriv DEMO $suffix, SSH-forwarded VNC localhost:$port"
done

echo
echo "VNC PASSWORD (copy privately): $pass"
echo "Bitvise C2S local forwards: 127.0.0.1:15900 -> 127.0.0.1:15900; 127.0.0.1:15901 -> 127.0.0.1:15901"
echo "Connect a VNC viewer to 127.0.0.1::15900 or 127.0.0.1::15901."
echo "Do not approve MT5 updates or restart existing MT5 terminals."
