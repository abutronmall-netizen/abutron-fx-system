#!/bin/bash
TD=$1; INI=$2; TO=$3; shift 3
B=/var/lib/abutron-mt5-verify/t0322-indtest
WINI="Z:${INI//\//\\}"
export TD WINI TO B EXTRA="$*"
unshare -n -m bash -c '
mount -t tmpfs t /tmp
exec setpriv --reuid=abutron_mt5_verify --regid=abutron_mt5_verify --init-groups env -i USER=abutron_mt5_verify LOGNAME=abutron_mt5_verify HOME=$B PATH=/usr/bin:/bin WINEPREFIX=$B/prefix WINEARCH=win64 WINEDEBUG=-all WINEDLLOVERRIDES="mscoree,mshtml=" \
 timeout $TO xvfb-run -n 777 -s "-screen 0 1280x800x24 -nolisten tcp" /opt/abutron/mt5-verifier-runtime/bin/wine $TD/terminal64.exe /portable "/config:$WINI" $EXTRA' > /tmp/t0322-wine.txt 2>&1
echo rc=$?
