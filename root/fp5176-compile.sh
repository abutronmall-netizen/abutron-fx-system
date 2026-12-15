#!/bin/bash
# compile one .mq5 with the verify MetaEditor as abutron_mt5_verify (no network)
F=$1; B=/var/lib/abutron-mt5-verify/t0322-indtest; T=$B/template
WF="Z:${F//\//\\}"; WL="Z:${F%.mq5}.compile.log"; WL="${WL//\//\\}"
export B T WF WL
unshare -n -m bash -c '
mount -t tmpfs t /tmp
setpriv --reuid=abutron_mt5_verify --regid=abutron_mt5_verify --init-groups env -i USER=abutron_mt5_verify LOGNAME=abutron_mt5_verify HOME=$B PATH=/usr/bin:/bin WINEPREFIX=$B/prefix WINEARCH=win64 WINEDEBUG=-all \
 timeout 180 xvfb-run -n 778 -s "-screen 0 1024x768x24 -nolisten tcp" /opt/abutron/apex-wine-source/bin/wine $T/MetaEditor64.exe /portable "/compile:$WF" "/log:$WL"' >/dev/null 2>&1
rc=$?; pkill -TERM -u abutron_mt5_verify 2>/dev/null; sleep 2; pkill -KILL -u abutron_mt5_verify 2>/dev/null; echo rc=$rc
