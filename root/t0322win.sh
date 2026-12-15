#!/bin/bash
# usage: t0322win.sh <terminaldir> <ini> <wait> [extra]  -> lists X windows after wait, saves xwd
TD=$1; INI=$2; WT=$3; shift 3
B=/var/lib/abutron-mt5-verify/t0322-indtest
WINI="Z:${INI//\//\\}"
export TD WINI WT B EXTRA="$*"
unshare -n -m bash -c '
mount -t tmpfs t /tmp
setpriv --reuid=abutron_mt5_verify --regid=abutron_mt5_verify --init-groups env -i USER=abutron_mt5_verify LOGNAME=abutron_mt5_verify HOME=$B PATH=/usr/bin:/bin WINEPREFIX=$B/prefix WINEARCH=win64 WINEDEBUG=-all WINEDLLOVERRIDES="mscoree,mshtml=" \
 timeout $((WT+15)) xvfb-run -n 777 -f /tmp/xa -s "-screen 0 1280x800x24 -nolisten tcp" /opt/abutron/mt5-verifier-runtime/bin/wine $TD/terminal64.exe /portable "/config:$WINI" $EXTRA > /tmp/w.txt 2>&1 &
sleep $WT
for w in $(DISPLAY=:777 XAUTHORITY=/tmp/xa xdotool search --onlyvisible --name "." 2>/dev/null); do echo "WIN $w: $(DISPLAY=:777 XAUTHORITY=/tmp/xa xdotool getwindowname $w)"; done
DISPLAY=:777 XAUTHORITY=/tmp/xa xwd -root -silent > '$B'/shot.xwd 2>/dev/null
wait'
echo done
