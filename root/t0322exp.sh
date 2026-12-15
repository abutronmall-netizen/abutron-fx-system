#!/bin/bash
# usage: t0322exp.sh <name> <ex5-path> <profile-mode: named|default|none> <startup-ea: 1|0> <timeout>
set -u
N=$1; EX=$2; PM=$3; EA=$4; TO=$5
B=/var/lib/abutron-mt5-verify/t0322-indtest; S=/usr/local/lib/abutron-fp0322-test-staging-20261125
TD=$B/run-$N; rm -rf $TD; cp -a $B/template $TD; rm -f $TD/MQL5/Indicators/ABUTRON/*.mq5
IND=$(basename $EX .ex5); cp $EX $TD/MQL5/Indicators/ABUTRON/
mkdir -p $TD/MQL5/Files
LOGIN=$(grep -o 'FP_H_LOGIN!="[0-9]*"' $S/AbutronFPLiveHistory0322.mq5 | grep -o '[0-9]*')
printf 'ABUTRON_FP_HISTORY_REQUEST_V1\n0123456789abcdef0123456789abcdef\n<num>-0000-4000-8000-000000000000\nFP_MARKETS\nFPMarketsSC-Live\n%s\nLIVE' "$LOGIN" > $TD/MQL5/Files/ABUTRON_FP_HISTORY_REQUEST_V1.txt
python3 - "$S/ABUTRON0322_READONLY/chart01.chr" "$TD" "$IND" "$PM" <<'P'
import sys,os
src,td,ind,pm=sys.argv[1:]
t=open(src,encoding='utf-16').read().replace('AbutronFPLiveHistory0322.ex5',ind+'.ex5')
dirs={'named':['TESTPROF'],'default':['Default'],'none':[],'tpl':[]}[pm]
if pm=='tpl':
  p=os.path.join(td,'MQL5/Profiles/Templates');os.makedirs(p,exist_ok=True)
  open(os.path.join(p,'abutron0322ro.tpl'),'w',encoding='utf-16',newline='').write(t.replace('period_type=1','period_type=0'))
for d in dirs:
  p=os.path.join(td,'MQL5/Profiles/Charts',d);os.makedirs(p,exist_ok=True)
  open(os.path.join(p,'chart01.chr'),'w',encoding='utf-16',newline='').write(t)
  open(os.path.join(p,'order.wnd'),'wb').write(open('/usr/local/lib/abutron-fp0322-test-staging-20261125/ABUTRON0322_READONLY/order.wnd','rb').read())
P
INI=$TD/start.ini
if [ "${BASES:-0}" = 1 ]; then mkdir -p $TD/bases; cp -a $B/bases-ro/. $TD/bases/; fi
{ [ "${BASES:-0}" = 1 ] && printf '[Common]\r\nLogin=%s\r\nServer=FPMarketsSC-Live\r\nKeepPrivate=0\r\nProxyEnable=0\r\n' "$LOGIN"; printf '[Experts]\r\nEnabled=1\r\nAllowLiveTrading=0\r\nAllowDllImport=0\r\n'
  [ "$EA" = 1 ] && printf '[StartUp]\r\nExpert=ABUTRON\\AbutronFPMarketsNativeFeedEA\r\nSymbol=EURUSD\r\nPeriod=M1\r\nShutdownTerminal=0\r\n'; [ "$PM" = tpl ] && printf 'Template=abutron0322ro\r\n'
  [ "$PM" = named ] && printf '[Charts]\r\nProfileLast=TESTPROF\r\n'; } > $INI
chown -R abutron_mt5_verify: $TD
EXTRA=""; [ "$PM" = named ] && EXTRA="/profile:TESTPROF"
/root/t0322run.sh $TD $INI $TO $EXTRA
echo "== $N journal"; iconv -f utf-16le -t utf-8 $TD/logs/*.log 2>/dev/null | tr -d '\r' | grep -vE "Tester|Cloud" | cut -f3- | cut -c1-150 | grep -iE "indicator|expert|profile|exit|stopped|error|fail|Startup" | head -15
echo "== $N mql5 log"; for f in $TD/MQL5/Logs/*.log $TD/MQL5/logs/*.log; do [ -f $f ] && iconv -f utf-16le -t utf-8 $f | tr -d '\r' | cut -f3- | cut -c1-160 | head -12; done
echo "== $N charts"; for f in $(find $TD/MQL5/Profiles/Charts -name '*.chr'); do echo "$f: $(iconv -f utf-16le -t utf-8 $f | tr -d '\r' | grep -cE '^<indicator>') indicators, $(iconv -f utf-16le -t utf-8 $f | tr -d '\r' | grep -oE 'path=Indicators[^ ]*|<expert>' | tr '\n' ' ')"; done | sed "s#$TD/##"
echo "== $N files"; ls -la $TD/MQL5/Files | tail -n +4
