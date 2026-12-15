#!/bin/bash
B=/root/backups/entry-quality-v2-20261125T141155Z
declare -A CID=([0512]=35b81a287b6a030f2f46ff426b135e6c [1622]=14eef404262094655b2040c8ced86a53 [1636]=80cf848587fcec6311dd93560c1c46c6 [2582]=6c396441ac5d4b76b2f1ffaf2951beb3)
changed=0
for a in 0512 1622 1636 2582; do
  D=/etc/systemd/system/abutron-v9-production-fp-$a.service.d
  if [ -f $D/zz-entry-quality-v2.conf ]; then echo "$a already applied"; continue; fi
  F=$(ls -t /var/lib/private/abutron-client-mt5-${CID[$a]}/terminal/MQL5/Files/ABUTRON_FP_ACCOUNT_HISTORY_V101_*.txt 2>/dev/null | head -1)
  read pos ord age < <(python3 -c "
import sys,time
L=open('$F',encoding='utf-8-sig').read().splitlines()
print(L[14],L[15],int(time.time())-int(L[6]))")
  if [ "$pos" = "0" ] && [ "$ord" = "0" ] && [ "$age" -lt 120 ]; then
    cp $B/zz-entry-quality-v2.conf $D/zz-entry-quality-v2.conf; chmod 644 $D/zz-entry-quality-v2.conf; changed=1
    echo "$a FLAT (pos=0 ord=0 export_age=${age}s) -> applied at $(date '+%H:%M:%S %Z')"
  else
    echo "$a NOT flat or stale (pos=$pos ord=$ord age=${age}s) -> waiting"
  fi
done
[ $changed = 1 ] && systemctl daemon-reload && echo daemon-reload done
